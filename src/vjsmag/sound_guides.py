"""Illustrative host recipes kept separate from version-specific evidence answers."""

from dataclasses import dataclass, field
from datetime import date

from .decision_journal import DecisionJournal
from .software import Answer, Catalog, Environment, Facet, Question, ReleaseKey, public_url


@dataclass(frozen=True)
class Recipe:
    product: str
    title: str
    steps: tuple[str, ...]
    primary_lead: str
    basis: str = field(default="illustrative_signal_logic", init=False)

    def __post_init__(self) -> None:
        public_url(self.primary_lead)


RECIPES = (
    Recipe("touchdesigner", "TouchDesigner CHOP routing",
           ("Choose a single input channel and confirm the project and source sample rates on the exact build.",
            "Use a spectrum-analysis stage and group low, mid and high bins using the declared band edges.",
            "Smooth a low-band level for brightness and map the high band to a bounded particle control.",
            "Use a threshold and cooldown stage for scene candidates. Rehearse on silence, then quiet and loud fixtures."),
           "https://docs.derivative.ca/Audio_Spectrum_CHOP"),
    Recipe("resolume", "Resolume parameter mapping",
           ("Locate the build's documented FFT source and select the intended composition, clip or external input scope.",
            "Start with a restricted effect-parameter range for low-band brightness and a separate mid-band motion range.",
            "Treat tempo and transport separately from FFT modulation. Use an explicit operator cue or a separately tested clock mapping.",
            "Check how the selected edition applies smoothing, gain and BPM when audio stops."),
           "https://resolume.com/support/en/audio-analysis"),
    Recipe("webgl", "Creative coding with a Web Audio front end",
           ("Keep device selection, capture rate and audio callback sizes separate from the visual draw loop.",
            "Compare the host analyser's bin scale with the local reference using a bin-centred tone.",
            "Read a timestamped snapshot at draw time and apply bounded controls for geometry and particle density.",
            "Use the newest confirmed beat grid with a short holdover. Fall back gracefully when timing is unknown."),
           "https://developer.mozilla.org/en-US/docs/Web/API/AnalyserNode"),
)


def recipe_compatibility(recipe: Recipe, release: ReleaseKey, environment: Environment, catalog: Catalog, *,
                         on: date, journal: DecisionJournal | None = None) -> Answer:
    """Apply the catalogue's exact-release evidence gate. A recipe alone supplies no host compatibility."""
    if release.product != recipe.product:
        raise ValueError("recipe_requires_matching_host_product")
    return catalog.answer(Question(release, environment, Facet.WORKFLOW, "sound_reactive_mapping"), on=on, journal=journal)
