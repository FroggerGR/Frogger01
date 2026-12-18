from enum import Enum

from pydantic import BaseModel


class FrogActivity(str, Enum):
    # Original 17 activities (100% backwards-compatible)
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"  # Legacy wire value; rendered strictly non-verbally (never open mouth)
    CODING = "coding"
    RESEARCHING = "researching"
    EXPLORING = "exploring"
    BUILDING = "building"
    IMAGING = "imaging"
    VIDEOING = "videoing"
    READING = "reading"
    WRITING = "writing"
    APPROVING = "approving"
    ALERTING = "alerting"
    SUCCESS = "success"
    ERROR = "error"
    BOOTING = "booting"

    # Expanded non-verbal expressive states (+18)
    CURIOUS = "curious"
    STRETCHING = "stretching"
    SIPPING = "sipping"
    CELEBRATING = "celebrating"
    STARGAZING = "stargazing"
    MEDITATING = "meditating"
    SNOOZING = "snoozing"
    WORLD_MAPPING = "world_mapping"
    DEBATING = "debating"
    GUARDING = "guarding"
    SKETCHING = "sketching"
    JUGGLING = "juggling"
    PEEKING = "peeking"
    NODDING = "nodding"
    WAVING = "waving"
    PUZZLED = "puzzled"
    EUREKA = "eureka"
    OVERNIGHT = "overnight"


class FrogProp(str, Enum):
    # Original 24 props (100% backwards-compatible)
    NONE = "none"
    PEN_PAPER = "pen_paper"
    MAGNIFIER = "magnifier"
    MICROSCOPE = "microscope"
    LANTERN = "lantern"
    CLIPBOARD = "clipboard"
    WRENCH = "wrench"
    SCREWDRIVER = "screwdriver"
    CAMERA = "camera"
    CLAPPERBOARD = "clapperboard"
    TELESCOPE = "telescope"
    SPACESHIP = "spaceship"
    ROCKET = "rocket"
    LAPTOP = "laptop"
    TERMINAL = "terminal"
    BOOK = "book"
    SCROLL = "scroll"
    HEADPHONES = "headphones"
    ANTENNA = "antenna"
    SHIELD = "shield"
    CHECKMARK = "checkmark"
    WARNING_FLAG = "warning_flag"
    COMPASS = "compass"
    BOOKMARK = "bookmark"

    # Expanded non-verbal props & scenelets (+14)
    TEACUP = "teacup"
    GLOBE_3D = "globe_3d"
    CONSTELLATION = "constellation"
    LIGHTBULB = "lightbulb"
    SCALES = "scales"
    MOON_STARS = "moon_stars"
    BLUEPRINT = "blueprint"
    HOURGLASS = "hourglass"
    TROPHY = "trophy"
    FIREFLIES = "fireflies"
    CRYSTAL_PRISM = "crystal_prism"
    LEAF_UMBRELLA = "leaf_umbrella"
    RADAR_DISH = "radar_dish"
    ORIGAMI = "origami"
    BINOCULARS = "binoculars"
    BOOM_MIC = "boom_mic"


class MascotStateEvent(BaseModel):
    activity: FrogActivity = FrogActivity.IDLE
    variant: int = 0
    glance_at_user: bool = False
    prop: str | None = None
