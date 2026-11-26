"""First decision of the bills agent: what kind of bill is this?

The model looks at the first page only and picks one kind from a fixed list. The schema allows
nothing else, so the answer is always one of the kinds code knows how to read.
Its choice is shown on the review screen, and a person can correct it: that is how it is measured.
"""

from typing import Literal, Optional

from pydantic import Field

from common.reading import Clean

KINDS = ("energy", "travel")


class BillKind(Clean):
    kind: Literal["energy", "travel", "not_supported"] = Field(
        description="energy = electricity, gas, heating or water bill. "
                    "travel = train or flight ticket, hotel invoice, taxi or car rental receipt. "
                    "not_supported = anything else")
    reason: Optional[str] = Field(max_length=120, description="A few words from the page that show the kind")


PROMPT = (
    "This is the first page of a document. Decide what kind of bill it is: "
    "energy (electricity, gas, heating, water), travel (train, flight, hotel, taxi, car rental) "
    "or not_supported (anything else). Give a short quote from the page as the reason."
)
