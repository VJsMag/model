"""A reusable taxonomy of sensing techniques and interaction design patterns."""

from dataclasses import dataclass

from .interaction import Modality


@dataclass(frozen=True)
class Technique:
    modality: Modality
    signal: str
    useful_for: str
    failure_to_check: str
    rehearsal: str


TECHNIQUES = (
    Technique(Modality.ENVIRONMENT, "Illuminance or temperature over time", "A slowly changing field or atmosphere",
              "Drift, light from the artwork, and a sensor placed in a local hotspot",
              "Hold the room state steady before testing a deliberate change"),
    Technique(Modality.DEPTH_CAMERA, "Coarse range within a bounded field of view", "Proximity zones and layered silhouettes",
              "Occlusion, reflective surfaces and invalid returns",
              "Check known in-range and out-of-range markers at several angles"),
    Technique(Modality.LIDAR, "Range samples using a specified scan pattern", "Spatial thresholds and distributed zones",
              "Missed returns at edges, reflectivity and changes in scan density",
              "Compare targets at independently measured distances and test a missing return"),
    Technique(Modality.MOTION_TRACKING, "An aggregate zone motion feature", "Gesture energy and collective movement",
              "Tracking dropout, unstable confidence and location changes at occlusion",
              "Rehearse intermittent visibility and verify a deliberate reacquisition interval"),
    Technique(Modality.OPTICAL_FLOW, "Apparent scene motion in raster pixels per second", "Texture flow and rhythmic motion",
              "Camera motion, low texture, changing light and projection feedback",
              "Repeat identical movement with the projection paused and at two frame rates"),
    Technique(Modality.INFRARED, "A reflected intensity or range feature", "A discreet presence zone or barrier interaction",
              "Ambient infrared, geometry and material-dependent returns",
              "Compare background and target response at representative ambient levels"),
    Technique(Modality.CAPACITIVE, "A scaled change in capacitance", "Contact, near-touch and a tactile invitation",
              "Baseline drift, moisture and different contact styles",
              "Test repeat touches across the surface and add a reachable alternate input"),
    Technique(Modality.CONTROLLER, "An intentional MIDI CC or OSC control value", "Explicit control and alternative access",
              "Repeated events, channel or address mismatch, and arbitration between controls",
              "Compare two intentional inputs and verify which can take precedence"),
)


@dataclass(frozen=True)
class InteractionPattern:
    name: str
    design_question: str
    technical_check: str


PATTERNS = (
    InteractionPattern("Direct response", "Can someone discover the link between an action and the result?",
                       "Measure acquisition-to-presentation latency and check the response range."),
    InteractionPattern("Intentional delay", "Does a gradual response invite attention or encourage a slower pace?",
                       "Measure time to reach the intended response after a known step."),
    InteractionPattern("Collective control", "How do multiple contributions complement or interrupt one another?",
                       "Test different input orders and explicitly choose mean, priority or conflict fallback."),
    InteractionPattern("Ambient fallback", "Can someone enjoy the work while opting out or when sensing is unavailable?",
                       "Check a no-input rehearsal and provide an equivalent reachable or non-sensing path."),
    InteractionPattern("Legible feedback", "Can people understand the response without relying on colour alone?",
                       "Rehearse the same cue with text or another perceivable channel."),
)
