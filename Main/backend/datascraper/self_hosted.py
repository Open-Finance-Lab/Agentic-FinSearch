"""Client for a self-hosted, OpenAI-compatible model server (e.g. vLLM)."""
import os
from typing import TypeVar

from openai import AsyncOpenAI, OpenAI

Client = TypeVar("Client", OpenAI, AsyncOpenAI)


def self_hosted_client(client_class: type[Client], base_url: str) -> Client:
    """A client that sends this server nothing from our OpenAI account.

    Left alone, the SDK fills in whatever is missing from the OPENAI_*
    environment variables, and this server may be a rented machine.
    """
    client = client_class(
        # Always explicit, or it would be OPENAI_API_KEY. "EMPTY" is vLLM's
        # convention for a server started without a key.
        api_key=os.getenv("GRANITE_API_KEY") or "EMPTY",
        base_url=base_url,
    )
    # OPENAI_ORG_ID and OPENAI_PROJECT_ID; passing None would read them again.
    client.organization = None
    client.project = None
    # OPENAI_CUSTOM_HEADERS, which can even replace the Authorization header.
    # The SDK has no public way to ignore it.
    client._custom_headers = {}
    return client
