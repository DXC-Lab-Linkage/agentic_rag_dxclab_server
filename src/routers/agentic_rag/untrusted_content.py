"""Mark search results from external sources as untrusted data (measure against indirect prompt injection)

Web pages and papers found by the search tools may contain text written to look like instructions
for the LLM (e.g. "Ignore the previous instructions and ..."). The search results are put into the
LLM prompts, so they are wrapped in markers and the prompts tell the LLM to treat the text between
the markers only as data.

This lowers the risk but cannot remove it completely, because the LLM still reads the text.
"""

import re

BEGIN_MARKER = "<<<BEGIN_UNTRUSTED_SEARCH_RESULT source={source}>>>"
END_MARKER = "<<<END_UNTRUSTED_SEARCH_RESULT>>>"

# Text that looks like a marker. Removed from the search result so that the result cannot close the block early.
_MARKER_PATTERN = re.compile(r"<<<\s*/?\s*(BEGIN|END)_UNTRUSTED_SEARCH_RESULT[^>]*>>>", re.IGNORECASE)


def wrap_untrusted(text: str, source: str) -> str:
    """
    Wrap a search result from an external source in markers.

    Args:
      text (str): Search result.
      source (str): Name of the source (e.g. "web", "arxiv", "rag").

    Returns:
      str: The wrapped text.
    """
    cleaned = _MARKER_PATTERN.sub("[removed marker]", text or "")
    return f"{BEGIN_MARKER.format(source=source)}\n{cleaned}\n{END_MARKER}"
