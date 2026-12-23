"""Find the @names in a message or prompt, ignoring code, quotes, paths and email addresses."""

import re

FENCE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
INLINE_CODE = re.compile(r"`[^`\n]*`")
QUOTE = re.compile(r"^\s*>.*$", re.MULTILINE)
# An @ at the start or after a space or bracket (so not an email), then a bus name. The name must
# end the token: a following / or another word character means a path like @src/app.py.
MENTION = re.compile(r"(?:^|(?<=[\s(\[{,]))@([A-Za-z0-9][A-Za-z0-9._-]{0,39})(?![A-Za-z0-9/\\@])")


def mentions(text: str) -> list[str]:
    """The @names in `text`, lowercased, in order, each once."""
    plain = QUOTE.sub("", INLINE_CODE.sub("", FENCE.sub("", text)))
    found: dict[str, None] = {}  # in order, and fast for a text full of them
    for raw in MENTION.findall(plain):
        name = raw.rstrip("._-").lower()  # "@backend." at the end of a sentence
        if name:
            found[name] = None
    return list(found)
