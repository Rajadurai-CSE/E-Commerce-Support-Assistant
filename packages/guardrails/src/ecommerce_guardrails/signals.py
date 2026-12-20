"""Customer wording shared by the assistant and independent support checks."""

import re


def declines_connection(content: str) -> bool:
    return bool(
        re.search(
            r"\b(?:(?:do not|don't|no need to|never)\s+(?:connect|transfer|escalate|"
            r"(?:want|need) (?:a |an )?(?:human|agent|person))|"
            r"(?:don't|do not|no need to|never) (?:want |need )?(?:to )?"
            r"(?:speak|talk|chat|be connected|be transferred)|"
            r"no (?:human|agent)|(?:i'll|i will|happy to|prefer to) wait)\b",
            content.casefold().replace("’", "'"),
        )
    )


def confirms_checks(content: str) -> bool:
    text = content.casefold().strip().replace("’", "'")
    if re.search(
        r"\b(?:haven't|didn't|not yet|not checked|have not|did not|not sure|"
        r"never checked|can't check|not confirmed)\b",
        text,
    ):
        return False
    return bool(
        re.search(
            r"^(?:yes|yeah|yep|confirmed)\b|^(?:i have|i did)[.! ]*$|"
            r"\b(?:checked|looked|verified|searched|asked|confirmed|done that)\b",
            text,
        )
    )


def human_request(content: str) -> str | None:
    text = content.casefold().replace("’", "'")
    if declines_connection(content):
        return None
    refuses = re.search(
        r"\b(?:waited (?:long )?enough|(?:can't|cannot|won't|will not|refuse to|"
        r"don't want to|do not want to|not going to) wait|no more waiting|"
        r"tired of waiting|done waiting|not waiting)\b",
        text,
    )
    person = re.search(
        r"^(?:a |an )?(?:human|agent|representative|operator|person)(?: please)?[.!? ]*$|"
        r"\b(?:need|want|like|speak to|talk to|chat with|speak with|"
        r"talk with|connect with|connect to|transfer to|get|reach)"
        r" (?:a |an )?(?:real |live |support )?(?:human|person|agent|representative|"
        r"operator|someone)\b|\b(?:connect me|transfer me|please escalate|escalate (?:this|my))\b",
        text,
    )
    return "refuse_wait" if refuses else "request" if person else None


def fraud_report(content: str) -> bool:
    text = content.casefold().replace("’", "'")
    return bool(
        re.search(
            r"\b(?:fraud(?:ulent)?|unauthori[sz]ed|unrecogn[iy][sz]ed|"
            r"didn't (?:make|authori[sz]e)|don't recogni[sz]e|stolen)\b",
            text,
        )
        and re.search(r"\b(?:payment|transaction|charge[ds]?|card|purchase|debit)\b", text)
    )
