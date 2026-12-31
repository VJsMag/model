"""Research prompts that describe a coverage plan without asserting a canon."""

from dataclasses import dataclass

from .history_types import Topic


TOPIC_QUESTIONS: dict[Topic, str] = {
    Topic.VISUAL_MUSIC: "How do image rhythm and audible or imagined sound relate in the work?",
    Topic.EXPERIMENTAL_FILM: "Which choices departed from the production or exhibition practices of the time and place?",
    Topic.EXPANDED_CINEMA: "How did projection, architecture, performance and spectators shape the event?",
    Topic.VIDEO_SYNTHESIS: "Which processes generated or transformed the signal, and who had access to the tools?",
    Topic.VIDEO_ART: "What role did recording, playback or distribution have in the work's form?",
    Topic.VJ_CULTURE: "How were live visual roles, scene networks and technical practices described locally?",
    Topic.LIVE_CINEMA: "What was assembled or performed live, and how did participants describe it?",
    Topic.INTERACTIVE_INSTALLATION: "Which actions changed the work and how did the installation invite those actions?",
    Topic.GENERATIVE_ART: "What did the artist specify, what did a system decide, and what varied between instances?",
    Topic.AUDIOVISUAL_COMPOSITION: "Which temporal and structural relations link sound and image in this version?",
    Topic.IMMERSIVE_MEDIA: "How did space, display, sound and audience position change the experience?",
    Topic.DEMOSCENE: "What do the available records say about platform constraints, authorship and circulation?",
    Topic.MEDIA_ART: "Which medium, labor practices and institutions shaped the production or preservation?",
}


@dataclass(frozen=True)
class CoverageLead:
    research_area: str
    question: str
    topics: tuple[Topic, ...]
    sources_to_seek: tuple[str, ...]


COVERAGE_QUEUE = (
    CoverageLead(
        "West African and diaspora networks",
        "What local terms and production roles appear in records of projection, community exhibition and feedback?",
        (Topic.VIDEO_ART, Topic.VJ_CULTURE, Topic.EXPANDED_CINEMA),
        ("local programmes and community archives", "permissioned oral histories", "regional-language criticism"),
    ),
    CoverageLead(
        "Latin America and the Caribbean",
        "How did workshop access and festival circulation shape local approaches to electronic images?",
        (Topic.VIDEO_SYNTHESIS, Topic.VIDEO_ART, Topic.MEDIA_ART),
        ("artist-run centres", "workshop records", "Spanish, Portuguese and locally relevant language catalogues"),
    ),
    CoverageLead(
        "South and Southeast Asia",
        "How did artists working across languages describe projected performance and public installations?",
        (Topic.LIVE_CINEMA, Topic.INTERACTIVE_INSTALLATION, Topic.IMMERSIVE_MEDIA),
        ("artist archives", "venue records", "local criticism and commissioned translation notes"),
    ),
    CoverageLead(
        "East Asian experimental media",
        "Which distinctions do local-language sources draw between moving-image experiments and exhibition formats?",
        (Topic.EXPERIMENTAL_FILM, Topic.EXPANDED_CINEMA, Topic.VISUAL_MUSIC),
        ("archive finding aids", "original-language catalogues", "scholarly and artist accounts"),
    ),
    CoverageLead(
        "Central and Eastern European networks",
        "How do platform records and local accounts change interpretations of collective production?",
        (Topic.DEMOSCENE, Topic.GENERATIVE_ART, Topic.AUDIOVISUAL_COMPOSITION),
        ("participant-maintained indexes", "local periodicals", "platform and exhibition documentation"),
    ),
    CoverageLead(
        "Pacific and Indigenous-led contexts",
        "What contexts and descriptions are local custodians willing to share for community-controlled work?",
        (Topic.MEDIA_ART, Topic.IMMERSIVE_MEDIA, Topic.INTERACTIVE_INSTALLATION),
        ("custodian-approved descriptions", "authorised artist testimony", "community-defined access protocols"),
    ),
)
