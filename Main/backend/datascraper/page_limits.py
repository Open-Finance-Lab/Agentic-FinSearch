"""How much of a fetched page reaches the model.

Both limits are counted in characters and read from the environment once, at
import. The defaults suit a hosted model billed per token. A self-hosted model
with a large context can raise them so pages arrive whole: compression keeps
the prose of a page but drops most of a table (see tests/test_page_limits.py).

Set PAGE_CONTENT_MAX_CHARS at least as high as PAGE_COMPRESS_MIN_CHARS, or
pages between the two are cut without being compressed.
"""
import os

# A fetched page longer than this is rewritten by the utility model.
COMPRESS_MIN_CHARS = int(os.getenv("PAGE_COMPRESS_MIN_CHARS", "4000"))

# Page text kept in a conversation's context is cut at this length.
CONTENT_MAX_CHARS = int(os.getenv("PAGE_CONTENT_MAX_CHARS", "10000"))
