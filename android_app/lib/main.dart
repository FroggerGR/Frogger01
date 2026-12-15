import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:webview_flutter/webview_flutter.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const FroggerCompanionApp());
}

const Color _kBgColor = Color(0xFF0D1014);
const Color _kSurfaceColor = Color(0xFF151A21);
const Color _kBorderColor = Color(0xFF242D38);
const Color _kAccentLime = Color(0xFF76FF03);
const Color _kAccentAmber = Color(0xFFFFB300);
const Color _kTextPrimary = Color(0xFFF1F5F9);
const Color _kTextSecondary = Color(0xFF94A3B8);

const List<String> _kDefaultHosts = <String>[
  'https://frogger.local',
  'https://192.168.4.1',
  'https://10.55.0.1',
];

enum _ProbeStatus {
  trusted,
  untrustedCert,
  unreachable,
}

enum _ConnectionPhase {
  discovering,
  connected,
  caRequired,
  unreachable,
}

enum _AlertKind {
  approvalRequired,
  systemUpdateAvailable,
}

class _SwarmAlert {
  const _SwarmAlert({
    required this.kind,
    required this.title,
    required this.message,
  });

  final _AlertKind kind;
  final String title;
  final String message;
}

class FroggerCompanionApp extends StatelessWidget {
  const FroggerCompanionApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Frogger 1',
      debugShowCheckedModeBanner: false,
      theme: ThemeData.dark().copyWith(
        scaffoldBackgroundColor: _kBgColor,
        colorScheme: const ColorScheme.dark(
          primary: _kAccentLime,
          secondary: _kAccentAmber,
          surface: _kSurfaceColor,
        ),
      ),
      home: const FroggerCompanionHome(),
    );
  }
}

class FroggerCompanionHome extends StatefulWidget {
  const FroggerCompanionHome({super.key});

  @override
  State<FroggerCompanionHome> createState() => _FroggerCompanionHomeState();
}

class _FroggerCompanionHomeState extends State<FroggerCompanionHome> {
  late final WebViewController _controller;

  _ConnectionPhase _phase = _ConnectionPhase.discovering;
  String _activeHost = _kDefaultHosts.first;
  String? _customHost;
  String _statusMessage = 'Searching for Frogger 1 on your local network…';
  bool _isWebViewLoading = false;

  int _discoveryGeneration = 0;

  WebSocket? _ws;
  StreamSubscription<dynamic>? _wsSubscription;
  Timer? _wsReconnectTimer;
  int _wsReconnectAttempts = 0;

  _SwarmAlert? _activeAlert;
  Timer? _alertAutoHideTimer;

  @override
  void initState() {
    super.initState();
    _controller = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..setBackgroundColor(_kBgColor)
      ..setNavigationDelegate(
        NavigationDelegate(
          onPageStarted: (_) {
            if (!mounted) return;
            setState(() => _isWebViewLoading = true);
          },
          onPageFinished: (_) {
            if (!mounted) return;
            setState(() => _isWebViewLoading = false);
          },
          onWebResourceError: _handleWebResourceError,
        ),
      );

    _discoverAndConnect();
  }

  @override
  void dispose() {
    _alertAutoHideTimer?.cancel();
    _disconnectWebSocket();
    super.dispose();
  }

  void _handleWebResourceError(WebResourceError error) {
    if (!mounted) return;
    if (error.isForMainFrame == false) return;

    final desc = error.description.toLowerCase();
    final isCertError =
        error.errorType == WebResourceErrorType.failedSslHandshake ||
            desc.contains('ssl') ||
            desc.contains('cert') ||
            desc.contains('trust') ||
            desc.contains('handshake');

    if (isCertError) {
      _disconnectWebSocket();
      setState(() {
        _isWebViewLoading = false;
        _phase = _ConnectionPhase.caRequired;
        _statusMessage =
            'Certificate verification failed for $_activeHost.';
      });
    }
  }

  Future<void> _discoverAndConnect({String? customHost}) async {
    final generation = ++_discoveryGeneration;
    _disconnectWebSocket();

    final candidates = customHost != null
        ? <String>[customHost]
        : <String>[
            if (_customHost != null && !_kDefaultHosts.contains(_customHost))
              _customHost!,
            ..._kDefaultHosts,
          ];

    if (mounted) {
      setState(() {
        _phase = _ConnectionPhase.discovering;
        _statusMessage = customHost != null
            ? 'Connecting to $customHost…'
            : 'Probing frogger.local, 192.168.4.1, and 10.55.0.1…';
      });
    }

    final results = await Future.wait<_ProbeStatus>(
      candidates.map(_probeHost),
    );

    if (!mounted || generation != _discoveryGeneration) return;

    String? trustedHost;
    String? untrustedHost;
    for (var i = 0; i < candidates.length; i++) {
      if (results[i] == _ProbeStatus.trusted && trustedHost == null) {
        trustedHost = candidates[i];
      } else if (results[i] == _ProbeStatus.untrustedCert &&
          untrustedHost == null) {
        untrustedHost = candidates[i];
      }
    }

    if (trustedHost != null) {
      setState(() {
        _activeHost = trustedHost!;
        _phase = _ConnectionPhase.connected;
        _isWebViewLoading = true;
      });
      await _controller.loadRequest(Uri.parse(trustedHost));
      _connectWebSocket(trustedHost);
      return;
    }

    if (untrustedHost != null) {
      setState(() {
        _activeHost = untrustedHost!;
        _phase = _ConnectionPhase.caRequired;
        _statusMessage =
            'Frogger 1 responded at $_activeHost, but Android does not trust its local Root CA yet.';
      });
      return;
    }

    setState(() {
      _activeHost = candidates.first;
      _phase = _ConnectionPhase.unreachable;
      _statusMessage =
          'Could not reach Frogger 1 on ${candidates.join(', ')}.';
    });
  }

  Future<_ProbeStatus> _probeHost(String hostUrl) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 3);
    try {
      final uri = Uri.parse('$hostUrl/manifest.webmanifest');
      final request =
          await client.getUrl(uri).timeout(const Duration(seconds: 3));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json, */*');
      final response = await request.close().timeout(const Duration(seconds: 3));
      await response.drain<void>();
      return response.statusCode < 500
          ? _ProbeStatus.trusted
          : _ProbeStatus.unreachable;
    } on HandshakeException {
      return _ProbeStatus.untrustedCert;
    } on TlsException {
      return _ProbeStatus.untrustedCert;
    } catch (_) {
      return _ProbeStatus.unreachable;
    } finally {
      client.close(force: true);
    }
  }

  Uri _buildWebSocketUri(String hostUrl) {
    final uri = Uri.parse(hostUrl);
    final wsScheme = uri.scheme == 'http' ? 'ws' : 'wss';
    return Uri(
      scheme: wsScheme,
      host: uri.host,
      port: uri.hasPort ? uri.port : null,
      path: '/api/v1/ws',
    );
  }

  Future<void> _connectWebSocket(String hostUrl) async {
    _disconnectWebSocket();
    final wsUri = _buildWebSocketUri(hostUrl);

    try {
      final socket = await WebSocket.connect(wsUri.toString())
          .timeout(const Duration(seconds: 6));

      if (!mounted ||
          _phase != _ConnectionPhase.connected ||
          _activeHost != hostUrl) {
        await socket.close();
        return;
      }

      _ws = socket;
      _wsReconnectAttempts = 0;
      _wsSubscription = socket.listen(
        _handleWebSocketMessage,
        onError: (_) => _scheduleWebSocketReconnect(hostUrl),
        onDone: () => _scheduleWebSocketReconnect(hostUrl),
        cancelOnError: true,
      );
    } on HandshakeException {
      if (!mounted || _activeHost != hostUrl) return;
      setState(() {
        _phase = _ConnectionPhase.caRequired;
        _statusMessage =
            'TLS handshake failed for $_activeHost. Install the Root CA to enable live alerts.';
      });
    } on TlsException {
      if (!mounted || _activeHost != hostUrl) return;
      setState(() {
        _phase = _ConnectionPhase.caRequired;
        _statusMessage =
            'TLS handshake failed for $_activeHost. Install the Root CA to enable live alerts.';
      });
    } catch (_) {
      _scheduleWebSocketReconnect(hostUrl);
    }
  }

  void _scheduleWebSocketReconnect(String hostUrl) {
    _wsSubscription?.cancel();
    _wsSubscription = null;
    _ws = null;

    if (!mounted ||
        _phase != _ConnectionPhase.connected ||
        _activeHost != hostUrl) {
      return;
    }

    _wsReconnectAttempts += 1;
    final delaySeconds =
        (2 * (1 << (_wsReconnectAttempts - 1).clamp(0, 4))).clamp(2, 30);
    _wsReconnectTimer?.cancel();
    _wsReconnectTimer = Timer(Duration(seconds: delaySeconds), () {
      if (mounted &&
          _phase == _ConnectionPhase.connected &&
          _activeHost == hostUrl) {
        _connectWebSocket(hostUrl);
      }
    });
  }

  void _disconnectWebSocket() {
    _wsReconnectTimer?.cancel();
    _wsReconnectTimer = null;
    _wsSubscription?.cancel();
    _wsSubscription = null;
    final socket = _ws;
    _ws = null;
    if (socket != null) {
      unawaited(socket.close());
    }
  }

  void _handleWebSocketMessage(dynamic raw) {
    if (!mounted || raw is! String) return;
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map<String, dynamic>) return;

      final type = decoded['type']?.toString();
      final data = decoded['data'] is Map<String, dynamic>
          ? decoded['data'] as Map<String, dynamic>
          : <String, dynamic>{};

      if (type == 'approval_required') {
        final role = data['role']?.toString() ?? 'Swarm Agent';
        final action = data['action_summary']?.toString() ??
            data['action']?.toString() ??
            'Action awaiting your review';
        HapticFeedback.heavyImpact();
        _showSwarmAlert(
          _SwarmAlert(
            kind: _AlertKind.approvalRequired,
            title: 'Approval Required',
            message: '$role — $action',
          ),
        );
      } else if (type == 'system_update_available') {
        final commit = data['latest_commit']?.toString() ??
            data['version']?.toString() ??
            'new release';
        HapticFeedback.mediumImpact();
        _showSwarmAlert(
          _SwarmAlert(
            kind: _AlertKind.systemUpdateAvailable,
            title: 'System Update Available',
            message: 'Frogger OS update ready ($commit)',
          ),
        );
      }
    } catch (_) {
      // Ignore malformed or unrelated WebSocket frames.
    }
  }

  void _showSwarmAlert(_SwarmAlert alert) {
    _alertAutoHideTimer?.cancel();
    setState(() => _activeAlert = alert);
    if (alert.kind == _AlertKind.systemUpdateAvailable) {
      _alertAutoHideTimer = Timer(const Duration(seconds: 12), () {
        if (mounted && _activeAlert == alert) {
          setState(() => _activeAlert = null);
        }
      });
    }
  }

  void _dismissAlert() {
    _alertAutoHideTimer?.cancel();
    if (mounted) {
      setState(() => _activeAlert = null);
    }
  }

  Future<void> _reviewInAgentsTab() async {
    HapticFeedback.selectionClick();
    _dismissAlert();
    try {
      await _controller.runJavaScript('''
        (() => {
          const tab = document.querySelector('.fg-tab[data-tab="agents"]');
          if (tab) {
            tab.click();
            const sub = document.querySelector('[data-subtab="ag-overview"]');
            if (sub) sub.click();
          } else {
            window.location.hash = '#agents';
          }
        })();
      ''');
    } catch (_) {
      await _controller.loadRequest(Uri.parse('$_activeHost/#agents'));
    }
  }

  Future<void> _openCaCert() async {
    HapticFeedback.lightImpact();
    final caUrl = '$_activeHost/ca.crt';
    await Clipboard.setData(ClipboardData(text: caUrl));
    try {
      await _controller.loadRequest(Uri.parse(caUrl));
    } catch (_) {
      // Fallback handled by clipboard copy + SnackBar guidance.
    }
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        backgroundColor: _kSurfaceColor,
        behavior: SnackBarBehavior.floating,
        content: Text(
          'Opening $caUrl (URL also copied if you prefer Chrome)',
          style: const TextStyle(color: _kTextPrimary, fontSize: 13),
        ),
      ),
    );
  }

  String? _normalizeHost(String raw) {
    final trimmed = raw.trim();
    if (trimmed.isEmpty) return null;
    final withScheme =
        trimmed.startsWith('http://') || trimmed.startsWith('https://')
            ? trimmed
            : 'https://$trimmed';
    final uri = Uri.tryParse(withScheme);
    if (uri == null || uri.host.isEmpty) return null;
    final portSuffix = uri.hasPort ? ':${uri.port}' : '';
    return '${uri.scheme}://${uri.host}$portSuffix';
  }

  Future<void> _showCustomHostDialog() async {
    final textController = TextEditingController(
      text: _customHost ?? _activeHost,
    );
    String? errorText;

    final selectedHost = await showDialog<String>(
      context: context,
      builder: (dialogContext) {
        return StatefulBuilder(
          builder: (context, setDialogState) {
            return AlertDialog(
              backgroundColor: _kSurfaceColor,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(16),
                side: const BorderSide(color: _kBorderColor),
              ),
              title: const Text(
                'Connect to Frogger Host',
                style: TextStyle(
                  color: _kTextPrimary,
                  fontSize: 18,
                  fontWeight: FontWeight.w600,
                ),
              ),
              content: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    'Enter an appliance hostname or IP address.',
                    style: TextStyle(color: _kTextSecondary, fontSize: 13),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: textController,
                    autofocus: true,
                    keyboardType: TextInputType.url,
                    style: const TextStyle(color: _kTextPrimary),
                    decoration: InputDecoration(
                      hintText: 'https://frogger.local',
                      hintStyle: const TextStyle(color: _kTextSecondary),
                      errorText: errorText,
                      filled: true,
                      fillColor: _kBgColor,
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(10),
                        borderSide: const BorderSide(color: _kBorderColor),
                      ),
                      focusedBorder: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(10),
                        borderSide: const BorderSide(color: _kAccentLime),
                      ),
                    ),
                    onSubmitted: (_) {
                      final normalized = _normalizeHost(textController.text);
                      if (normalized == null) {
                        setDialogState(
                          () => errorText = 'Enter a valid host or IP address',
                        );
                      } else {
                        Navigator.of(dialogContext).pop(normalized);
                      }
                    },
                  ),
                  const SizedBox(height: 12),
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    children: _kDefaultHosts.map((host) {
                      final label = host.replaceFirst('https://', '');
                      return ActionChip(
                        backgroundColor: _kBgColor,
                        side: const BorderSide(color: _kBorderColor),
                        label: Text(
                          label,
                          style: const TextStyle(
                            color: _kTextSecondary,
                            fontSize: 12,
                          ),
                        ),
                        onPressed: () {
                          textController.text = host;
                          setDialogState(() => errorText = null);
                        },
                      );
                    }).toList(),
                  ),
                ],
              ),
              actions: [
                TextButton(
                  onPressed: () => Navigator.of(dialogContext).pop(),
                  child: const Text(
                    'Cancel',
                    style: TextStyle(color: _kTextSecondary),
                  ),
                ),
                FilledButton(
                  style: FilledButton.styleFrom(
                    backgroundColor: _kAccentLime,
                    foregroundColor: _kBgColor,
                  ),
                  onPressed: () {
                    final normalized = _normalizeHost(textController.text);
                    if (normalized == null) {
                      setDialogState(
                        () => errorText = 'Enter a valid host or IP address',
                      );
                      return;
                    }
                    Navigator.of(dialogContext).pop(normalized);
                  },
                  child: const Text(
                    'Connect',
                    style: TextStyle(fontWeight: FontWeight.w600),
                  ),
                ),
              ],
            );
          },
        );
      },
    );

    textController.dispose();

    if (selectedHost != null && mounted) {
      _customHost = selectedHost;
      await _discoverAndConnect(customHost: selectedHost);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: _kBgColor,
      body: SafeArea(
        child: Stack(
          children: [
            Positioned.fill(
              child: WebViewWidget(controller: _controller),
            ),
            if (_phase == _ConnectionPhase.connected && _isWebViewLoading)
              const Positioned(
                top: 0,
                left: 0,
                right: 0,
                child: LinearProgressIndicator(
                  minHeight: 2,
                  backgroundColor: Colors.transparent,
                  color: _kAccentLime,
                ),
              ),
            if (_phase == _ConnectionPhase.connected)
              Positioned(
                right: 12,
                bottom: 12,
                child: Material(
                  color: _kSurfaceColor.withAlpha(224),
                  shape: const CircleBorder(
                    side: BorderSide(color: _kBorderColor),
                  ),
                  child: IconButton(
                    tooltip: 'Switch Frogger Host',
                    icon: const Icon(
                      Icons.dns_rounded,
                      size: 18,
                      color: _kTextSecondary,
                    ),
                    onPressed: _showCustomHostDialog,
                  ),
                ),
              ),
            if (_phase == _ConnectionPhase.discovering) _buildDiscoveringView(),
            if (_phase == _ConnectionPhase.caRequired) _buildCaSetupCard(),
            if (_phase == _ConnectionPhase.unreachable) _buildUnreachableCard(),
            if (_activeAlert != null && _phase == _ConnectionPhase.connected)
              _buildAlertBanner(_activeAlert!),
          ],
        ),
      ),
    );
  }

  Widget _buildDiscoveringView() {
    return Positioned.fill(
      child: Container(
        color: _kBgColor,
        padding: const EdgeInsets.all(24),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 420),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const SizedBox(
                  width: 36,
                  height: 36,
                  child: CircularProgressIndicator(
                    strokeWidth: 2.8,
                    color: _kAccentLime,
                  ),
                ),
                const SizedBox(height: 20),
                const Text(
                  'Connecting to Frogger 1',
                  style: TextStyle(
                    color: _kTextPrimary,
                    fontSize: 19,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  _statusMessage,
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    color: _kTextSecondary,
                    fontSize: 13.5,
                    height: 1.45,
                  ),
                ),
                const SizedBox(height: 20),
                TextButton.icon(
                  onPressed: _showCustomHostDialog,
                  icon: const Icon(Icons.edit_rounded, size: 16),
                  label: const Text('Use Custom Host'),
                  style: TextButton.styleFrom(foregroundColor: _kAccentLime),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildCaSetupCard() {
    final caUrl = '$_activeHost/ca.crt';
    return Positioned.fill(
      child: Container(
        color: _kBgColor,
        padding: const EdgeInsets.all(24),
        child: Center(
          child: SingleChildScrollView(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 440),
              child: Container(
                padding: const EdgeInsets.all(24),
                decoration: BoxDecoration(
                  color: _kSurfaceColor,
                  borderRadius: BorderRadius.circular(18),
                  border: Border.all(color: _kBorderColor),
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Container(
                          width: 40,
                          height: 40,
                          decoration: BoxDecoration(
                            color: _kAccentLime.withAlpha(31),
                            borderRadius: BorderRadius.circular(12),
                          ),
                          child: const Icon(
                            Icons.verified_user_outlined,
                            color: _kAccentLime,
                            size: 22,
                          ),
                        ),
                        const SizedBox(width: 12),
                        const Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                'Trust Local Root CA',
                                style: TextStyle(
                                  color: _kTextPrimary,
                                  fontSize: 18,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                              SizedBox(height: 2),
                              Text(
                                'One-time HTTPS setup for this device',
                                style: TextStyle(
                                  color: _kTextSecondary,
                                  fontSize: 12.5,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 16),
                    Text(
                      _statusMessage,
                      style: const TextStyle(
                        color: _kTextSecondary,
                        fontSize: 13.5,
                        height: 1.45,
                      ),
                    ),
                    const SizedBox(height: 16),
                    Container(
                      width: double.infinity,
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: _kBgColor,
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(color: _kBorderColor),
                      ),
                      child: const Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          _SetupStep(
                            number: '1',
                            text: 'Download the certificate using the button below.',
                          ),
                          SizedBox(height: 8),
                          _SetupStep(
                            number: '2',
                            text:
                                'Open Android Settings → Security → Encryption & credentials → Install a certificate → CA certificate.',
                          ),
                          SizedBox(height: 8),
                          _SetupStep(
                            number: '3',
                            text:
                                'Select frogger-ca.crt, confirm installation, then tap Retry Connection.',
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 18),
                    SizedBox(
                      width: double.infinity,
                      child: FilledButton.icon(
                        style: FilledButton.styleFrom(
                          backgroundColor: _kAccentLime,
                          foregroundColor: _kBgColor,
                          padding: const EdgeInsets.symmetric(vertical: 14),
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(12),
                          ),
                        ),
                        onPressed: _openCaCert,
                        icon: const Icon(Icons.download_rounded, size: 18),
                        label: const Text(
                          'Download / Open CA Certificate',
                          style: TextStyle(fontWeight: FontWeight.w600),
                        ),
                      ),
                    ),
                    const SizedBox(height: 8),
                    Center(
                      child: Text(
                        caUrl,
                        style: const TextStyle(
                          color: _kTextSecondary,
                          fontSize: 11.5,
                          fontFamily: 'monospace',
                        ),
                      ),
                    ),
                    const SizedBox(height: 16),
                    Row(
                      children: [
                        Expanded(
                          child: OutlinedButton(
                            style: OutlinedButton.styleFrom(
                              foregroundColor: _kTextPrimary,
                              side: const BorderSide(color: _kBorderColor),
                              padding: const EdgeInsets.symmetric(vertical: 12),
                              shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(10),
                              ),
                            ),
                            onPressed: () =>
                                _discoverAndConnect(customHost: _activeHost),
                            child: const Text('Retry Connection'),
                          ),
                        ),
                        const SizedBox(width: 10),
                        OutlinedButton(
                          style: OutlinedButton.styleFrom(
                            foregroundColor: _kTextSecondary,
                            side: const BorderSide(color: _kBorderColor),
                            padding: const EdgeInsets.symmetric(
                              horizontal: 14,
                              vertical: 12,
                            ),
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(10),
                            ),
                          ),
                          onPressed: _showCustomHostDialog,
                          child: const Text('Change Host'),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildUnreachableCard() {
    return Positioned.fill(
      child: Container(
        color: _kBgColor,
        padding: const EdgeInsets.all(24),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 420),
            child: Container(
              padding: const EdgeInsets.all(24),
              decoration: BoxDecoration(
                color: _kSurfaceColor,
                borderRadius: BorderRadius.circular(18),
                border: Border.all(color: _kBorderColor),
              ),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(
                    Icons.wifi_off_rounded,
                    color: _kAccentAmber,
                    size: 36,
                  ),
                  const SizedBox(height: 14),
                  const Text(
                    'Frogger 1 Not Reachable',
                    style: TextStyle(
                      color: _kTextPrimary,
                      fontSize: 18,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    _statusMessage,
                    textAlign: TextAlign.center,
                    style: const TextStyle(
                      color: _kTextSecondary,
                      fontSize: 13.5,
                      height: 1.45,
                    ),
                  ),
                  const SizedBox(height: 20),
                  Row(
                    children: [
                      Expanded(
                        child: FilledButton(
                          style: FilledButton.styleFrom(
                            backgroundColor: _kAccentLime,
                            foregroundColor: _kBgColor,
                            padding: const EdgeInsets.symmetric(vertical: 12),
                          ),
                          onPressed: () => _discoverAndConnect(),
                          child: const Text(
                            'Auto-Discover',
                            style: TextStyle(fontWeight: FontWeight.w600),
                          ),
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: OutlinedButton(
                          style: OutlinedButton.styleFrom(
                            foregroundColor: _kTextPrimary,
                            side: const BorderSide(color: _kBorderColor),
                            padding: const EdgeInsets.symmetric(vertical: 12),
                          ),
                          onPressed: _showCustomHostDialog,
                          child: const Text('Custom Host'),
                        ),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildAlertBanner(_SwarmAlert alert) {
    final isApproval = alert.kind == _AlertKind.approvalRequired;
    final accentColor = isApproval ? _kAccentAmber : _kAccentLime;
    final icon = isApproval
        ? Icons.gpp_maybe_rounded
        : Icons.system_update_rounded;

    return Positioned(
      top: 10,
      left: 12,
      right: 12,
      child: Material(
        color: Colors.transparent,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
          decoration: BoxDecoration(
            color: _kSurfaceColor.withAlpha(245),
            borderRadius: BorderRadius.circular(14),
            border: Border.all(
              color: accentColor.withAlpha(140),
              width: 1.2,
            ),
            boxShadow: const [
              BoxShadow(
                color: Color(0x88000000),
                blurRadius: 16,
                offset: Offset(0, 6),
              ),
            ],
          ),
          child: Row(
            children: [
              Container(
                width: 34,
                height: 34,
                decoration: BoxDecoration(
                  color: accentColor.withAlpha(36),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Icon(icon, color: accentColor, size: 19),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      alert.title,
                      style: TextStyle(
                        color: accentColor,
                        fontSize: 13,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      alert.message,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        color: _kTextPrimary,
                        fontSize: 12.5,
                        height: 1.3,
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              FilledButton(
                style: FilledButton.styleFrom(
                  backgroundColor: accentColor,
                  foregroundColor: _kBgColor,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 8,
                  ),
                  minimumSize: Size.zero,
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(9),
                  ),
                ),
                onPressed: _reviewInAgentsTab,
                child: const Text(
                  'Review',
                  style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700),
                ),
              ),
              const SizedBox(width: 4),
              IconButton(
                visualDensity: VisualDensity.compact,
                padding: EdgeInsets.zero,
                constraints: const BoxConstraints(minWidth: 28, minHeight: 28),
                icon: const Icon(
                  Icons.close_rounded,
                  size: 17,
                  color: _kTextSecondary,
                ),
                onPressed: _dismissAlert,
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _SetupStep extends StatelessWidget {
  const _SetupStep({
    required this.number,
    required this.text,
  });

  final String number;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          width: 20,
          height: 20,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: _kSurfaceColor,
            borderRadius: BorderRadius.circular(6),
            border: Border.all(color: _kBorderColor),
          ),
          child: Text(
            number,
            style: const TextStyle(
              color: _kAccentLime,
              fontSize: 11,
              fontWeight: FontWeight.w700,
            ),
          ),
        ),
        const SizedBox(width: 10),
        Expanded(
          child: Text(
            text,
            style: const TextStyle(
              color: _kTextPrimary,
              fontSize: 12.5,
              height: 1.4,
            ),
          ),
        ),
      ],
    );
  }
}
