"""Self-Healing Web: sites detect and repair their own broken links
and assets from mirrors, fossils and peers -- with provenance for every
patch and an explicit refusal whenever a repair would be a guess about
meaning.  See CONTRACT.md / SPEC.md."""

from .core import (
    HealReport,
    Issue,
    Patch,
    Refusal,
    Site,
    Source,
    detect,
    heal,
)

__all__ = [
    "Site",
    "Source",
    "Issue",
    "Patch",
    "Refusal",
    "HealReport",
    "detect",
    "heal",
]
