"""Thread-safe LLM API client for vLLM/OpenAI/litellm."""

import os
import random
import threading
import time
from typing import Dict, List, Optional

import openai

from criteralign.config.settings import ModelConfig


class JudgeAPIClient:
    """Thread-safe API client for judge model calls.

    For vLLM/sglang models, uses native openai.OpenAI(base_url=...) instead
    of mutating litellm globals. For litellm/openai models, uses litellm.
    """

    def __init__(self, model_config: ModelConfig, model_name: str = ""):
        self.model_config = model_config
        self.model_name = model_name
        self._lock = threading.Lock()
        self._last_request_time = 0.0
        self._request_count = 0

        # Create appropriate client
        if model_config.api_type in ('sglang', 'vllm'):
            self._client = openai.OpenAI(
                base_url=model_config.api_base,
                api_key="dummy",
            )
            # Use custom_model_path if specified, else strip openai/ prefix
            if model_config.custom_model_path:
                self._actual_model = model_config.custom_model_path
            else:
                self._actual_model = model_config.model_id.replace("openai/", "")
            self._use_native_openai = True
        elif model_config.api_type == 'openai':
            api_key = os.getenv('OPENAI_API_KEY', '')
            self._client = openai.OpenAI(api_key=api_key)
            self._actual_model = model_config.model_id
            self._use_native_openai = True
        else:
            # litellm for Bedrock etc.
            self._use_native_openai = False
            self._actual_model = model_config.model_id

    def _rate_limit(self):
        """Simple thread-safe rate limiting."""
        with self._lock:
            now = time.time()
            elapsed = now - self._last_request_time
            interval = self.model_config.min_request_interval
            if elapsed < interval:
                time.sleep(interval - elapsed)
            self._last_request_time = time.time()
            self._request_count += 1

    def call(self, messages: List[Dict], max_retries: int = 100,
             temperature: float = 0, max_tokens: int = 4000,
             timeout: Optional[int] = None) -> Optional[str]:
        """Call the judge model and return response text.

        Returns:
            Response string, None on failure, "CONTEXT_WINDOW_EXCEEDED" on context errors.
        """
        thread_name = threading.current_thread().name
        is_local = self.model_config.api_type in ('sglang', 'vllm')
        if timeout is None:
            timeout = 300 if is_local else 60

        for attempt in range(max_retries):
            try:
                self._rate_limit()

                if attempt > 0:
                    jitter = random.uniform(0.1, 0.5) * attempt
                    time.sleep(jitter)

                if self._use_native_openai:
                    # GPT-5 (and other newer reasoning models) replaced
                    # `max_tokens` with `max_completion_tokens` and ignore
                    # `temperature`. Match this when the model id starts
                    # with `gpt-5` (covers gpt-5, gpt-5-mini, gpt-5-pro,
                    # snapshots like `gpt-5-2025-08-XX`).
                    is_gpt5 = self._actual_model.startswith("gpt-5")
                    kwargs = dict(
                        model=self._actual_model,
                        messages=messages,
                        timeout=timeout,
                    )
                    if is_gpt5:
                        kwargs["max_completion_tokens"] = max_tokens
                    else:
                        kwargs["temperature"] = temperature
                        kwargs["max_tokens"] = max_tokens
                    response = self._client.chat.completions.create(**kwargs)
                    content = response.choices[0].message.content
                else:
                    import litellm
                    litellm_kwargs = dict(
                        model=self._actual_model,
                        messages=messages,
                        max_tokens=max_tokens,
                        timeout=timeout,
                    )
                    # Anthropic dropped `temperature` from claude-opus-4-7 / claude-haiku-4-5 onward.
                    if not any(m in self._actual_model for m in ("claude-opus-4-7", "claude-haiku-4-5")):
                        litellm_kwargs["temperature"] = temperature
                    if self.model_config.extra_headers:
                        litellm_kwargs["extra_headers"] = dict(self.model_config.extra_headers)
                    response = litellm.completion(**litellm_kwargs)
                    content = response['choices'][0]['message']['content']

                if content:
                    return content
                raise Exception("Empty response from judge model")

            except Exception as e:
                error_str = str(e).lower()
                print(f"[Thread-{thread_name}] API error attempt {attempt+1}/{max_retries}: {e}")

                # Context window exceeded — not retriable
                context_errors = (
                    "context window", "input is too long", "context_length_exceeded",
                    "maximum context", "string too long", "maximum length"
                )
                if any(err in error_str for err in context_errors):
                    print(f"[Thread-{thread_name}] Context window exceeded")
                    return "CONTEXT_WINDOW_EXCEEDED"

                # Connection refused — server not running, fail fast
                connection_errors = (
                    "connection refused", "connect call failed",
                    "no route to host", "name or service not known",
                )
                if any(err in error_str for err in connection_errors):
                    if attempt >= 2:  # Give it 3 tries then give up
                        print(f"[Thread-{thread_name}] Server unreachable after {attempt+1} attempts")
                        return None

                if attempt == max_retries - 1:
                    print(f"[Thread-{thread_name}] Max retries reached")
                    return None

                # Backoff strategy
                if "rate_limit" in error_str or "429" in error_str:
                    backoff = min(60, 5 * (attempt + 1))
                elif any(code in error_str for code in ("500", "502", "503")):
                    backoff = min(30, 3 * (attempt + 1))
                elif any(err in error_str for err in connection_errors):
                    backoff = 3  # Short backoff for connection errors
                else:
                    backoff = 10

                print(f"[Thread-{thread_name}] Waiting {backoff}s before retry...")
                time.sleep(backoff)

        return None


class ConversionClient:
    """Client for JSON format conversion using gpt-4.1-mini."""

    def __init__(self):
        api_key = os.getenv('OPENAI_API_KEY', '')
        self._client = openai.OpenAI(api_key=api_key) if api_key else None

    def repair_json(self, malformed_json: str, max_retries: int = 3) -> Optional[str]:
        """Ask gpt-4.1-mini to repair a malformed JSON response.

        Handles: non-JSON preamble text (apology prefixes), unescaped double-quotes
        inside string values, and other formatting issues.  Requires OPENAI_API_KEY.
        """
        if not self._client:
            return None

        prompt = (
            "The following response contains a JSON object that may have one or more issues:\n"
            "1. Non-JSON preamble text (e.g. an apology or explanation before the JSON block).\n"
            "2. Unescaped double-quote characters inside string values.\n"
            "Extract the JSON object, fix all issues, and return ONLY valid JSON. "
            "Do not change any values — only fix formatting/escaping.\n\n"
            f"{malformed_json}"
        )
        messages = [{"role": "user", "content": prompt}]

        for attempt in range(max_retries):
            try:
                if attempt > 0:
                    time.sleep(0.5)
                response = self._client.chat.completions.create(
                    model="gpt-4.1-mini-2025-04-14",
                    messages=messages,
                    temperature=0,
                    max_tokens=16000,
                    timeout=60,
                )
                content = response.choices[0].message.content
                if content and content != "CONTEXT_WINDOW_EXCEEDED":
                    return content
            except Exception as e:
                error_str = str(e).lower()
                if any(err in error_str for err in ("context window", "input is too long",
                       "context_length_exceeded", "string too long", "maximum length")):
                    return "CONTEXT_WINDOW_EXCEEDED"
                if attempt == max_retries - 1:
                    return None
                time.sleep(2 * (attempt + 1))

        return None

    def convert_to_json(self, original_response: str, max_retries: int = 3) -> Optional[str]:
        """Call gpt-4.1-mini to convert malformed response to JSON."""
        if not self._client:
            return None

        prompt = f"""The following is a response from a judge model that should be in JSON format, but it's not properly formatted.
Please convert it to the required JSON format. "reasoning" is a single paragraph explanation without line breaks. Any quotation marks within the text should be properly escaped for a valid JSON format.

The expected JSON format should be:
{{
    "Overall": {{
        "winner": "A" | "B" | "TIE",
        "reasoning": "explanation for the overall judgment"
    }},
}}

Original response:
{original_response}

Please output ONLY the JSON format, no additional text or explanation."""

        messages = [{"role": "user", "content": prompt}]

        for attempt in range(max_retries):
            try:
                if attempt > 0:
                    time.sleep(0.5)
                response = self._client.chat.completions.create(
                    model="gpt-4.1-mini-2025-04-14",
                    messages=messages,
                    temperature=0,
                    max_tokens=2000,
                    timeout=30,
                )
                content = response.choices[0].message.content
                print(content)
                if content and content != "CONTEXT_WINDOW_EXCEEDED":
                    return content
            except Exception as e:
                error_str = str(e).lower()
                if any(err in error_str for err in ("context window", "input is too long",
                       "context_length_exceeded", "string too long", "maximum length")):
                    return "CONTEXT_WINDOW_EXCEEDED"
                if attempt == max_retries - 1:
                    return None
                time.sleep(2 * (attempt + 1))

        return None
