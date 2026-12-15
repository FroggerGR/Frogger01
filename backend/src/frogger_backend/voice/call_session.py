import asyncio
import json
import re
import uuid
import wave
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from fastapi import WebSocket, WebSocketDisconnect

from frogger_backend.agent.swarm import CANONICAL_ROLES, AgentSpawnSpec, FroggerSwarmOrchestrator
from frogger_backend.core.events import EventBus
from frogger_backend.core.store import DEFAULT_SYSTEM_PROMPT, prepend_system_prompt
from frogger_backend.orchestrator.tool_registry import ToolContext, safe_parse_tool_args
from frogger_backend.schemas.mascot import FrogActivity, MascotStateEvent


def _parse_voice_tool_args(raw_args: Any) -> dict[str, Any]:
    parsed = safe_parse_tool_args(raw_args)
    if isinstance(parsed, tuple) and parsed:
        parsed = parsed[0]
    return parsed if isinstance(parsed, dict) else {}


def _voice_tool_result_text(res: Any) -> str:
    llm_c = getattr(res, "llm_content", None)
    if isinstance(llm_c, str) and llm_c:
        return llm_c
    if hasattr(res, "to_event_dict") and callable(res.to_event_dict):
        return json.dumps(res.to_event_dict(), default=str)
    if isinstance(res, (dict, list)):
        return json.dumps(res, default=str)
    return str(res)

BARGE_IN_FRAMES_REQUIRED = 3
_SENTENCE_BOUNDARY_RE = re.compile(r"[.!?\n]\s*$")
_TTS_CLEAN_RE = re.compile(r"[`*_#>\[\]]")
_VOICE_MAX_RECENT_TURNS = 6

CALL_SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "search_knowledge",
        "description": "Search local RAG documents and files uploaded during this call or conversation.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}

CALL_SPAWN_TOOL = {
    "type": "function",
    "function": {
        "name": "spawn_swarm_agent",
        "description": (
            "Spawn one or more specialized AI sub-agents in parallel on Frogger 1 while staying "
            "on the live voice call. Roles: " + ", ".join(f"'{r}'" for r in CANONICAL_ROLES) + "."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "agents": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "role": {
                                "type": "string",
                                "enum": CANONICAL_ROLES,
                            },
                            "name": {"type": "string"},
                            "objective": {"type": "string"},
                            "system_persona": {"type": "string"},
                            "retain_on_standby": {"type": "boolean"},
                            "retention_mode": {"type": "string", "enum": ["ephemeral", "project", "chat"]},
                        },
                        "required": ["role", "name", "objective"],
                    },
                }
            },
            "required": ["agents"],
        },
    },
}


class NpuVoiceCallManager:
    """
    Full-duplex, barge-in-capable voice call controller pinned to CIX Sky1 Zhouyi Z3 NPU.
    - NPU handles Moonshine v2 streaming ASR + Kokoro-82M streaming TTS.
    - Main Qwen4-35B-A3B handles reasoning and live `spawn_agents` tool orchestration.
    """

    def __init__(
        self,
        event_bus: EventBus,
        llama_url: str,
        swarm_orchestrator: FroggerSwarmOrchestrator,
        moonshine_model_dir: Path,
        kokoro_model_dir: Path,
        fallback_npu_runner: Any = None,
        state_store: Any = None,
        llm_router: Any = None,
        tool_registry: Any = None,
        llm_http: httpx.AsyncClient | None = None,
        throughput_gate: Any = None,
    ) -> None:
        self._events = event_bus
        self._llama_url = llama_url.rstrip("/")
        self._swarm = swarm_orchestrator
        self._moonshine_dir = moonshine_model_dir
        self._kokoro_dir = kokoro_model_dir
        self._fallback_runner = fallback_npu_runner
        self._store = state_store
        self._llm_router = llm_router
        self._tool_registry = tool_registry
        self._throughput_gate = (
            throughput_gate
            if throughput_gate is not None
            else getattr(swarm_orchestrator, "_gate", None)
        )
        self._stt_session = None
        self._stt_tokenizer = None
        self._kokoro = None
        self._active_voice = "af_heart"
        self._owns_http = llm_http is None
        self._http = llm_http or httpx.AsyncClient(
            timeout=180.0,
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
        )

    def set_tool_registry(self, registry: Any) -> None:
        self._tool_registry = registry

    def set_http_client(self, llm_http: httpx.AsyncClient) -> None:
        self._http = llm_http
        self._owns_http = False

    async def shutdown(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    @staticmethod
    def _compact_history(history: list[dict[str, Any]], max_turns: int = _VOICE_MAX_RECENT_TURNS) -> None:
        """Keep messages[0] immutable and compact older turns into a single recap when > max_turns."""
        if len(history) <= 1:
            return
        body = history[1:]
        user_indices = [
            idx
            for idx, m in enumerate(body)
            if m.get("role") == "user"
            and not str(m.get("content") or "").startswith("[Earlier Call Recap]:")
        ]
        if len(user_indices) <= max_turns:
            return
        cut_idx = user_indices[-max_turns]
        older = body[:cut_idx]
        recent = body[cut_idx:]
        recap_bits: list[str] = []
        for m in older:
            role = m.get("role", "")
            content = str(m.get("content") or "").strip()
            if not content:
                continue
            if content.startswith("[Earlier Call Recap]:"):
                recap_bits.append(content[len("[Earlier Call Recap]:"):].strip()[:300])
            elif role == "user":
                recap_bits.append(f"U: {content[:120]}")
            elif role == "assistant":
                recap_bits.append(f"A: {content[:120]}")
        recap_text = " | ".join(recap_bits[-8:])[:600]
        compacted: list[dict[str, Any]] = [history[0]]
        if recap_text:
            compacted.append({"role": "user", "content": f"[Earlier Call Recap]: {recap_text}"})
        compacted.extend(recent)
        history[:] = compacted

    def _build_call_messages(
        self,
        history: list[dict[str, Any]],
        ephemeral_rag: str = "",
    ) -> list[dict[str, Any]]:
        active_sys_prompt = (
            self._store.get_system_prompt() if self._store is not None else DEFAULT_SYSTEM_PROMPT
        )
        if self._tool_registry is not None:
            cap_prompt = self._tool_registry.system_capability_prompt("voice")
            if cap_prompt:
                active_sys_prompt = f"{active_sys_prompt}\n\n{cap_prompt}"
        msgs = prepend_system_prompt(active_sys_prompt, history)
        if ephemeral_rag:
            for idx in range(len(msgs) - 1, 0, -1):
                if msgs[idx].get("role") == "user":
                    msgs[idx] = {
                        **msgs[idx],
                        "content": f"{msgs[idx].get('content') or ''}\n\n[Relevant Local Files]:\n{ephemeral_rag}",
                    }
                    break
        return msgs

    def _init_npu_engines(self) -> None:
        if self._stt_session is not None:
            return
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError:
            return

        providers = (
            ["ZhouyiExecutionProvider", "CixAipuExecutionProvider", "CPUExecutionProvider"]
            if Path("/dev/aipu0").exists()
            else ["CPUExecutionProvider"]
        )
        sess_opts = ort.SessionOptions()
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        stt_onnx = self._moonshine_dir / "moonshine-medium-streaming.onnx"
        tok_json = self._moonshine_dir / "tokenizer.json"
        if stt_onnx.exists():
            self._stt_session = ort.InferenceSession(
                str(stt_onnx), sess_options=sess_opts, providers=providers
            )
        if tok_json.exists():
            self._stt_tokenizer = Tokenizer.from_file(str(tok_json))

        kokoro_onnx = self._kokoro_dir / "kokoro-v1_0.onnx"
        voices_bin = self._kokoro_dir / "voices-v1_0.bin"
        if kokoro_onnx.exists() and voices_bin.exists():
            from kokoro_onnx import Kokoro
            self._kokoro = Kokoro(str(kokoro_onnx), str(voices_bin))

    async def handle_call_socket(self, ws: WebSocket) -> None:
        await ws.accept()
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._init_npu_engines)

        active_conv_id = ws.query_params.get("conv_id", "")
        use_cloud = ws.query_params.get("use_cloud", "0").strip().lower() in ("1", "true", "yes", "on")
        cloud_state: dict[str, bool] = {"use_cloud": use_cloud}
        await ws.send_json({"type": "cloud_status", "use_cloud": use_cloud})
        audio_ring = bytearray()
        speaking_task: asyncio.Task[None] | None = None
        cancel_speech = asyncio.Event()
        current_turn_id: str | None = None
        noise_floor = 0.015
        voiced_frames = 0
        history: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    "You are Frog on a live voice call via Frogger 1. Respond in plain, concise spoken English "
                    "(1-3 short natural sentences; no markdown, bullet lists, or code formatting). When asked to "
                    "build apps, generate images/videos, or run complex tasks, invoke `spawn_swarm_agent` "
                    "immediately while giving a brief spoken status update."
                ),
            }
        ]

        await self._events.publish(
            "mascot",
            MascotStateEvent(activity=FrogActivity.LISTENING, prop="headphones", glance_at_user=True).model_dump(),
        )

        async def cancel_current_turn() -> None:
            nonlocal speaking_task, voiced_frames
            voiced_frames = 0
            cancel_speech.set()
            if speaking_task and not speaking_task.done():
                speaking_task.cancel()
                try:
                    await speaking_task
                except asyncio.CancelledError:
                    pass
            try:
                await ws.send_json({"type": "barge_in_clear", "turn_id": current_turn_id})
            except Exception:
                pass

        try:
            while True:
                packet = await ws.receive()
                if "bytes" in packet and packet["bytes"]:
                    pcm_chunk = packet["bytes"]
                    audio_ring.extend(pcm_chunk)
                    if len(audio_ring) > 960_000:
                        del audio_ring[: len(audio_ring) - 960_000]

                    samples = np.frombuffer(pcm_chunk, dtype=np.int16).astype(np.float32) / 32768.0
                    rms = float(np.sqrt(np.mean(samples**2))) if len(samples) else 0.0
                    barge_threshold = max(0.04, noise_floor * 2.5)
                    if speaking_task and not speaking_task.done():
                        if rms > barge_threshold:
                            voiced_frames += 1
                            if voiced_frames >= BARGE_IN_FRAMES_REQUIRED:
                                await cancel_current_turn()
                        else:
                            voiced_frames = 0
                            noise_floor = 0.95 * noise_floor + 0.05 * rms
                    else:
                        voiced_frames = 0
                        if rms < max(0.05, noise_floor * 2.0):
                            noise_floor = 0.92 * noise_floor + 0.08 * rms

                elif "text" in packet and packet["text"]:
                    ctrl = json.loads(packet["text"])
                    msg_type = ctrl.get("type")
                    if msg_type == "set_voice" and ctrl.get("voice"):
                        self._active_voice = str(ctrl["voice"])
                    elif msg_type == "set_conv" and ctrl.get("conv_id"):
                        active_conv_id = str(ctrl["conv_id"])
                    elif msg_type == "set_cloud":
                        raw_cloud = ctrl.get("use_cloud", False)
                        if isinstance(raw_cloud, str):
                            use_cloud = raw_cloud.strip().lower() in ("1", "true", "yes", "on")
                        else:
                            use_cloud = bool(raw_cloud)
                        cloud_state["use_cloud"] = use_cloud
                        await ws.send_json({"type": "cloud_status", "use_cloud": use_cloud})
                    elif msg_type == "attachment_added":
                        if ctrl.get("conv_id"):
                            active_conv_id = str(ctrl["conv_id"])
                        fname = str(ctrl.get("title", "uploaded file"))
                        attach_err = str(ctrl.get("error", "")).strip()
                        doc_id = str(ctrl.get("doc_id", "")).strip()
                        if attach_err:
                            history.append({
                                "role": "user",
                                "content": (
                                    f"[System Notice: User attempted to attach '{fname}' during this call, but upload failed "
                                    f"({attach_err}). Let the user know if they ask about this file.]"
                                ),
                            })
                            await self._events.publish(
                                "mascot",
                                MascotStateEvent(activity=FrogActivity.ERROR, prop="warning_flag", glance_at_user=True).model_dump(),
                            )
                            continue
                        doc = None
                        lookup_err = ""
                        if self._store:
                            try:
                                if doc_id:
                                    doc = self._store.get_knowledge_doc(doc_id)
                                if doc is None:
                                    for d in self._store.list_knowledge_docs(conv_id=active_conv_id):
                                        if d.get("title") == fname:
                                            doc = self._store.get_knowledge_doc(d["id"])
                                            break
                            except Exception as exc:
                                lookup_err = str(exc)
                        excerpt = (doc.get("content") or "")[:4000].strip() if doc else ""
                        if excerpt and doc:
                            history.append({
                                "role": "user",
                                "content": f"[System Notice: User attached file '{fname}' during this call. Content excerpt:\n{excerpt[:2400]}]",
                            })
                            await ws.send_json({
                                "type": "call_citations",
                                "citations": [{"doc_id": doc["id"], "title": fname, "snippet": excerpt[:300]}],
                            })
                            await self._events.publish(
                                "mascot",
                                MascotStateEvent(activity=FrogActivity.READING, prop="scroll", glance_at_user=True).model_dump(),
                            )
                        else:
                            reason = lookup_err or "document could not be retrieved or had no extractable text"
                            history.append({
                                "role": "user",
                                "content": (
                                    f"[System Notice: User attached '{fname}' during this call, but content injection failed ({reason}). "
                                    "You may try search_knowledge or inform the user.]"
                                ),
                            })
                            await self._events.publish(
                                "mascot",
                                MascotStateEvent(activity=FrogActivity.ERROR, prop="warning_flag", glance_at_user=True).model_dump(),
                            )
                    elif msg_type == "end_of_speech" and len(audio_ring) >= 3200:
                        raw_pcm = bytes(audio_ring)
                        audio_ring.clear()
                        await cancel_current_turn()
                        cancel_speech.clear()
                        current_turn_id = f"turn-{uuid.uuid4().hex[:8]}"
                        speaking_task = asyncio.create_task(
                            self._process_turn(
                                ws,
                                raw_pcm,
                                history,
                                cancel_speech,
                                active_conv_id,
                                use_cloud,
                                turn_id=current_turn_id,
                                cloud_state=cloud_state,
                            )
                        )
                    elif msg_type == "interrupt":
                        await cancel_current_turn()

        except WebSocketDisconnect:
            await cancel_current_turn()
            await self._events.publish(
                "mascot", MascotStateEvent(activity=FrogActivity.IDLE).model_dump()
            )

    async def _transcribe_npu(self, pcm16_bytes: bytes) -> str:
        loop = asyncio.get_running_loop()
        if self._stt_session is not None and self._stt_tokenizer is not None:
            audio_f32 = np.frombuffer(pcm16_bytes, dtype=np.int16).astype(np.float32) / 32768.0
            audio_in = np.expand_dims(audio_f32, axis=0)

            def _run_stt() -> str:
                outputs = self._stt_session.run(None, {"input_values": audio_in})
                token_ids = outputs[0][0].tolist()
                return self._stt_tokenizer.decode(token_ids, skip_special_tokens=True).strip()

            return await loop.run_in_executor(None, _run_stt)

        if self._fallback_runner is not None:
            import tempfile
            import wave

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
                with wave.open(tmp.name, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(pcm16_bytes)
                return await self._fallback_runner.transcribe(Path(tmp.name))
        return ""

    async def _synthesize_sentence_npu(self, sentence: str) -> bytes:
        clean = _TTS_CLEAN_RE.sub("", sentence).strip()
        if not clean:
            return b""
        loop = asyncio.get_running_loop()
        voice = self._active_voice

        if self._kokoro is not None:
            def _run_tts() -> bytes:
                samples, _ = self._kokoro.create(clean, voice=voice, speed=1.05, lang="en-us")
                pcm16 = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
                return pcm16.tobytes()

            return await loop.run_in_executor(None, _run_tts)

        if self._fallback_runner is not None:
            chunk_id = f"call_chunk_{uuid.uuid4().hex[:8]}"
            wav_path = Path(await self._fallback_runner.synthesize_speech(clean, chunk_id))
            try:
                try:
                    with wave.open(str(wav_path), "rb") as wf:
                        return wf.readframes(wf.getnframes())
                except (wave.Error, EOFError, OSError):
                    raw = wav_path.read_bytes() if wav_path.exists() else b""
                    if raw.startswith(b"RIFF"):
                        return raw[44:] if len(raw) > 44 else b""
                    return raw
            finally:
                try:
                    wav_path.unlink(missing_ok=True)
                except OSError:
                    pass
        return b""

    async def _speak_text(
        self, ws: WebSocket, text: str, cancel_speech: asyncio.Event
    ) -> None:
        if cancel_speech.is_set() or not text.strip():
            return
        pcm_out = await self._synthesize_sentence_npu(text)
        if pcm_out and not cancel_speech.is_set():
            await ws.send_bytes(pcm_out)

    async def _process_turn(
        self,
        ws: WebSocket,
        raw_pcm: bytes,
        history: list[dict[str, Any]],
        cancel_speech: asyncio.Event,
        conv_id: str = "",
        use_cloud: bool = False,
        turn_id: str | None = None,
        cloud_state: dict[str, bool] | None = None,
    ) -> None:
        tid = turn_id or f"turn-{uuid.uuid4().hex[:8]}"
        await ws.send_json({"type": "turn_start", "turn_id": tid})
        await self._events.publish(
            "mascot", MascotStateEvent(activity=FrogActivity.THINKING, prop="antenna").model_dump()
        )
        user_text = await self._transcribe_npu(raw_pcm)
        if not user_text:
            await self._events.publish(
                "mascot", MascotStateEvent(activity=FrogActivity.LISTENING, prop="headphones").model_dump()
            )
            return

        await ws.send_json({"type": "transcript", "role": "user", "text": user_text, "final": True, "turn_id": tid})
        citations = (
            await asyncio.to_thread(self._store.search_knowledge, user_text, conv_id=conv_id, limit=3)
            if self._store
            else []
        )
        ephemeral_rag = ""
        if citations:
            await ws.send_json({"type": "call_citations", "citations": citations})
            ephemeral_rag = "\n".join(
                f"[{i+1}] {c['title']}: {str(c.get('snippet') or '')[:350]}"
                for i, c in enumerate(citations)
            )[:1400]
        history.append({"role": "user", "content": user_text})
        self._compact_history(history)

        await self._events.publish(
            "mascot", MascotStateEvent(activity=FrogActivity.SPEAKING, prop="headphones", glance_at_user=True).model_dump()
        )

        expanded_tools: set[str] = set()

        async def ws_emit(event_or_type: Any, data: dict[str, Any] | None = None) -> None:
            if cancel_speech.is_set():
                return
            if isinstance(event_or_type, str):
                payload = {"type": event_or_type, **(data or {})}
            elif isinstance(event_or_type, dict):
                payload = dict(event_or_type)
            else:
                return
            if payload.get("type") in ("tool_start", "tool_result", "feature_handoff", "artifact", "call_agents_spawned"):
                payload.setdefault("turn_id", tid)
                try:
                    await ws.send_json(payload)
                except Exception:
                    pass

        for _ in range(4):
            if cancel_speech.is_set():
                break

            spoken_so_far: list[str] = []
            sentence_buf = ""
            tool_calls_acc: dict[int, dict[str, Any]] = {}

            tts_queue: asyncio.Queue[str | None] = asyncio.Queue()

            async def _tts_worker() -> None:
                while True:
                    chunk = await tts_queue.get()
                    try:
                        if chunk is None:
                            break
                        if not cancel_speech.is_set():
                            await self._speak_text(ws, chunk, cancel_speech)
                    finally:
                        tts_queue.task_done()

            tts_task = asyncio.create_task(_tts_worker())
            stream_failed = False

            active_use_cloud = (
                bool(cloud_state.get("use_cloud", use_cloud))
                if cloud_state is not None
                else bool(use_cloud)
            )
            llm_url, llm_headers, llm_model, is_cloud = (
                self._llm_router(use_cloud=active_use_cloud, default_model="qwen4-35b-a3b")
                if self._llm_router
                else (f"{self._llama_url}/v1/chat/completions", {}, "qwen4-35b-a3b", False)
            )
            gate_acquired = False
            try:
                call_messages = self._build_call_messages(history, ephemeral_rag=ephemeral_rag)
                voice_tools = (
                    self._tool_registry.openai_schemas(
                        "voice",
                        include_deferred=False,
                        expanded_names=expanded_tools,
                    )
                    if self._tool_registry is not None
                    else [CALL_SPAWN_TOOL, CALL_SEARCH_TOOL]
                )
                req_json: dict[str, Any] = {
                    "model": llm_model,
                    "messages": call_messages,
                    "stream": True,
                    "temperature": 0.65,
                    "max_tokens": 180,
                }
                if not is_cloud:
                    prefix_cache = True
                    if self._store is not None and hasattr(self._store, "get_setting"):
                        try:
                            prefix_cache = bool(self._store.get_setting("prefix_cache_enabled", True))
                        except Exception:
                            prefix_cache = True
                    if prefix_cache:
                        req_json["cache_prompt"] = True
                    req_json["chat_template_kwargs"] = {"enable_thinking": False}
                if voice_tools:
                    req_json["tools"] = voice_tools
                lease = (
                    self._swarm._get_model_lease()
                    if (not is_cloud and self._swarm is not None and hasattr(self._swarm, "_get_model_lease"))
                    else None
                )
                llm_slot_fn = getattr(lease, "llm_slot", None) if lease is not None else None
                async with AsyncExitStack() as llm_stack:
                    if not is_cloud and callable(llm_slot_fn):
                        await llm_stack.enter_async_context(llm_slot_fn())
                    if self._throughput_gate is not None:
                        await self._throughput_gate.acquire(is_cloud=is_cloud, priority=100)
                        gate_acquired = True
                    resp = await llm_stack.enter_async_context(
                        self._http.stream(
                            "POST",
                            llm_url,
                            headers=llm_headers,
                            json=req_json,
                        )
                    )
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if cancel_speech.is_set():
                            break
                        if not line.startswith("data: ") or line == "data: [DONE]":
                            continue

                        delta = json.loads(line[6:])["choices"][0].get("delta", {})

                        for tc in delta.get("tool_calls") or []:
                            idx = tc.get("index", 0)
                            entry = tool_calls_acc.setdefault(
                                idx,
                                {
                                    "id": tc.get("id") or f"call_{idx}",
                                    "type": "function",
                                    "function": {"name": "", "arguments": ""},
                                },
                            )
                            if tc.get("id"):
                                entry["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                entry["function"]["name"] += fn["name"]
                            if fn.get("arguments"):
                                entry["function"]["arguments"] += fn["arguments"]

                        token = delta.get("content") or ""
                        if token:
                            sentence_buf += token
                            await ws.send_json(
                                {"type": "transcript_delta", "role": "assistant", "delta": token, "turn_id": tid}
                            )
                            if _SENTENCE_BOUNDARY_RE.search(sentence_buf) and len(sentence_buf.strip()) >= 10:
                                chunk_text = sentence_buf.strip()
                                sentence_buf = ""
                                spoken_so_far.append(chunk_text)
                                await tts_queue.put(chunk_text)

                if sentence_buf.strip() and not cancel_speech.is_set():
                    chunk_text = sentence_buf.strip()
                    sentence_buf = ""
                    spoken_so_far.append(chunk_text)
                    await tts_queue.put(chunk_text)

            except asyncio.CancelledError:
                tts_task.cancel()
                try:
                    await tts_task
                except asyncio.CancelledError:
                    pass
                raise
            except Exception as exc:
                stream_failed = True
                err_msg = f"{'Cloud' if is_cloud else 'Local'} LLM unavailable during voice turn: {exc}"
                await self._events.publish(
                    "mascot", MascotStateEvent(activity=FrogActivity.ERROR, prop="warning_flag").model_dump()
                )
                await ws.send_json({"type": "call_error", "message": err_msg})
                await ws.send_json({"type": "transcript_delta", "role": "assistant", "delta": err_msg, "turn_id": tid})
            finally:
                if gate_acquired and self._throughput_gate is not None:
                    await self._throughput_gate.release(is_cloud=is_cloud)
                    gate_acquired = False
                if not tts_task.done():
                    if cancel_speech.is_set():
                        tts_task.cancel()
                        try:
                            await tts_task
                        except asyncio.CancelledError:
                            pass
                    else:
                        await tts_queue.put(None)
                        try:
                            await tts_task
                        except asyncio.CancelledError:
                            pass

            if stream_failed:
                break

            committed_text = " ".join(spoken_so_far).strip()

            if tool_calls_acc and not cancel_speech.is_set():
                ordered_calls = [tool_calls_acc[k] for k in sorted(tool_calls_acc)]
                history.append(
                    {
                        "role": "assistant",
                        "content": committed_text or None,
                        "tool_calls": ordered_calls,
                    }
                )
                for tc in ordered_calls:
                    fn_name = tc["function"]["name"]
                    args = _parse_voice_tool_args(tc["function"].get("arguments"))
                    if self._tool_registry is not None:
                        ctx = ToolContext(
                            surface="voice",
                            conv_id=conv_id,
                            use_cloud=active_use_cloud,
                            emit=ws_emit,
                        )
                        tool_res = await self._tool_registry.execute(
                            tc["id"],
                            fn_name,
                            args,
                            ctx,
                            expanded_names=expanded_tools,
                        )
                        res_data = getattr(tool_res, "data", None)
                        if isinstance(res_data, dict):
                            for key in ("expanded", "discovered", "tools"):
                                extra = res_data.get(key)
                                if isinstance(extra, list):
                                    for item in extra:
                                        if isinstance(item, str) and item.strip():
                                            expanded_tools.add(item.strip())
                                        elif isinstance(item, dict) and item.get("name"):
                                            expanded_tools.add(str(item["name"]).strip())
                        history.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc["id"],
                                "content": _voice_tool_result_text(tool_res),
                            }
                        )
                    elif fn_name in ("spawn_agents", "spawn_swarm_agent"):
                        specs = [
                            AgentSpawnSpec(**{**a, "surface": "voice", "conv_id": conv_id})
                            for a in args.get("agents", [])
                            if isinstance(a, dict)
                        ]
                        await ws.send_json({
                            "type": "call_agents_spawned",
                            "agents": [{"name": s.name, "role": s.role.value} for s in specs],
                        })
                        await ws.send_json(
                            {
                                "type": "transcript_delta",
                                "role": "assistant",
                                "delta": f" [Spawning {len(specs)} agents...] ",
                                "turn_id": tid,
                            }
                        )
                        results = await self._swarm.spawn_batch(specs, depth=0, parent_id="voice_call")
                        history.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc["id"],
                                "content": json.dumps([r.model_dump() for r in results]),
                            }
                        )
                    elif fn_name == "search_knowledge":
                        q = str(args.get("query", ""))
                        hits = await asyncio.to_thread(self._store.search_knowledge, q, conv_id=conv_id, limit=4) if self._store else []
                        if hits:
                            await ws.send_json({"type": "call_citations", "citations": hits})
                        history.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc["id"],
                                "content": json.dumps(hits),
                            }
                        )
                continue

            if committed_text:
                history.append({"role": "assistant", "content": committed_text})
            break

        await ws.send_json({"type": "turn_complete", "turn_id": tid, "interrupted": cancel_speech.is_set()})
        await self._events.publish(
            "mascot", MascotStateEvent(activity=FrogActivity.LISTENING, prop="headphones").model_dump()
        )
