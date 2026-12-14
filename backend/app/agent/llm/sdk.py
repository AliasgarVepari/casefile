"""What the `anthropic` and `openai` SDKs have in common.

Both come from the same generator: the same error classes under the same names, and clients
built with the same arguments. The helpers here take the SDK module, so each provider's client
imports its SDK only when it is first used (the site starts on a tenth of a CPU).

Retries are switched off wherever a client is built (`max_retries=0`), as for Gemini: a 429
means a quota is spent, and retrying would only keep the investigation waiting.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from app.agent.llm.base import KeyRejected, LLMClient, LLMError, RateLimited


def failure(sdk: Any, error: Exception, who: str) -> LLMError:
    """Our error for one the SDK raised, most specific first. A rejected key's message never
    repeats what the provider said: some providers quote part of the key."""
    if isinstance(error, sdk.RateLimitError):
        return RateLimited(f"{who} refused with 429: {error}")
    if isinstance(error, sdk.AuthenticationError | sdk.PermissionDeniedError):
        return KeyRejected(f"{who} rejected the API key (HTTP {error.status_code})")
    if isinstance(error, sdk.APIStatusError):
        if error.status_code == 402:
            # No balance left. Like a spent quota, it is the key's owner who can fix it.
            return RateLimited(f"{who} refused for billing (HTTP 402)")
        return LLMError(f"{who} request failed (HTTP {error.status_code}): {error}")
    return LLMError(f"{who} request failed ({type(error).__name__}): {error}")


class SdkKeys:
    """Model clients for keys that visitors lend to the site, and a free check that a key
    works: looking a model up costs nothing and fails for a key the provider does not accept."""

    # The provider's name, as the page shows it.
    label: str

    def __init__(
        self,
        model: str,
        *,
        timeout_s: float = 30.0,
        check_timeout_s: float = 10.0,
        wrap: Callable[[LLMClient], LLMClient] = lambda client: client,
    ) -> None:
        """`wrap` goes round each key's client: the app's own per-minute cap, one per key."""
        self.model = model
        self._timeout_s = timeout_s
        self._check_timeout_s = check_timeout_s
        self._wrap = wrap

    def _client(self, key: str) -> LLMClient:
        raise NotImplementedError

    def _sdk(self) -> Any:
        raise NotImplementedError

    def _look_up(self, key: str) -> Awaitable[Any]:
        """A request that costs nothing and needs a working key."""
        raise NotImplementedError

    def client(self, key: str) -> LLMClient:
        return self._wrap(self._client(key))

    async def check(self, key: str) -> None:
        sdk = self._sdk()
        # `from None` throughout, and no provider text: either may carry the key.
        try:
            await self._look_up(key)
        except Exception as error:
            found = failure(sdk, error, self.label)
            if isinstance(found, KeyRejected):
                raise KeyRejected(str(found)) from None
            if isinstance(error, sdk.NotFoundError):
                raise LLMError(f"this key cannot use the model {self.model}") from None
            status = getattr(error, "status_code", None)
            detail = f"HTTP {status}" if status else type(error).__name__
            raise LLMError(f"could not check the key with {self.label} ({detail})") from None
