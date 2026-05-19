"""High-level judge composing prompt_builder + api_client + response_parser."""

import threading
from typing import Dict, List, Optional, Tuple

from criteralign.config.settings import Settings, ModelConfig
from criteralign.judge.prompt_builder import load_prompt_template, build_judge_messages
from criteralign.judge.api_client import JudgeAPIClient
from criteralign.judge.response_parser import extract_judgment, parse_json_judgment


class CodeArenaJudger:
    """Code Arena judge that evaluates Response A vs Response B.

    Thread-safe. Each instance binds to one judge model.
    """

    def __init__(self, settings: Settings, judge_model_id: str,
                 prompts_dir: str = "src/criteralign/prompts", include_output: bool = True,
                 max_tokens: int = 4000,
                 guidance: str = "",
                 category_guidance_map: Optional[Dict[str, str]] = None):
        self.settings = settings
        self.judge_model_id = judge_model_id
        self.include_output = include_output
        self.max_tokens = max_tokens

        self.model_config = settings.get_model_config(judge_model_id)
        self.api_client = JudgeAPIClient(self.model_config, judge_model_id)
        raw_template = load_prompt_template(prompts_dir, include_output)
        # Substitute {GUIDANCE} at load time (category is per-sample, handled in judge()).
        self.template = raw_template.replace("{GUIDANCE}", guidance or "(none)")
        self.category_guidance_map = category_guidance_map or {}

        self._lock = threading.Lock()
        self._request_count = 0

    def judge(
        self,
        instruction: str,
        model_a_code: str,
        model_b_code: str,
        model_a_name: str = "A",
        model_b_name: str = "B",
        model_a_output: Optional[str] = None,
        model_b_output: Optional[str] = None,
        model_a_screenshot: Optional[str] = None,
        model_b_screenshot: Optional[str] = None,
        category: Optional[str] = None,
    ) -> Tuple[str, Dict, List[Dict]]:
        """Judge two model outputs.

        Returns:
            (judgment, json_data, messages) where judgment is
            vote_left/vote_right/vote_tie/vote_both_bad/error
        """
        thread_name = threading.current_thread().name

        # Substitute per-sample {CATEGORY_GUIDANCE} placeholder. Empty-string if
        # no category map or category key not present.
        cat_text = self.category_guidance_map.get(category or "", "") if self.category_guidance_map else ""
        template_filled = self.template.replace("{CATEGORY_GUIDANCE}", cat_text or "(none)")

        # Build messages
        messages = build_judge_messages(
            template=template_filled,
            instruction=instruction,
            model_a_code=model_a_code,
            model_b_code=model_b_code,
            model_a_output=model_a_output if self.include_output else None,
            model_b_output=model_b_output if self.include_output else None,
            model_a_screenshot=model_a_screenshot if self.include_output else None,
            model_b_screenshot=model_b_screenshot if self.include_output else None,
            content_limits=self.settings.content_limits,
            image_settings=self.settings.image_settings,
            include_output=self.include_output,
        )

        # Call API
        response = self.api_client.call(messages, max_tokens=self.max_tokens)

        if response is None:
            print(f"[Thread-{thread_name}] Judge model failed for {model_a_name} vs {model_b_name}")
            return "error", {}, messages

        if response == "CONTEXT_WINDOW_EXCEEDED":
            print(f"[Thread-{thread_name}] Context window exceeded")
            return "error", {}, messages

        # Parse response
        judgment = extract_judgment(response)
        json_data, _ = parse_json_judgment(response)

        with self._lock:
            self._request_count += 1

        return judgment, json_data, messages

    def get_statistics(self) -> Dict:
        with self._lock:
            return {
                "total_requests": self._request_count,
                "judge_model_id": self.judge_model_id,
            }
