"""Prompt template loading, message building, and image processing."""

import base64
import io
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image

from criteralign.config.settings import ContentLimits, ImageSettings


def load_prompt_template(prompts_dir: str, include_output: bool = True) -> str:
    """Load judge prompt template from file."""
    prompts_path = Path(prompts_dir)
    if include_output:
        prompt_file = prompts_path / "judge_prompt_unified.md"
    else:
        prompt_file = prompts_path / "judge_prompt_unified_no_output.md"

    if prompt_file.exists():
        with open(prompt_file, 'r', encoding='utf-8') as f:
            return f.read().strip()

    raise FileNotFoundError(f"Prompt file not found: {prompt_file}")


def compress_screenshot(
    image_base64: str,
    max_size: Tuple[int, int] = (1024, 768),
    quality: int = 70,
    enabled: bool = True,
) -> str:
    """Compress base64 encoded image to reduce data size.

    Returns compressed base64 string, or original on failure/disabled.
    """
    if not enabled or not image_base64:
        return image_base64

    try:
        image_data = base64.b64decode(image_base64)
        image = Image.open(io.BytesIO(image_data))

        if image.mode in ('RGBA', 'LA', 'P'):
            image = image.convert('RGB')

        image.thumbnail(max_size, Image.Resampling.LANCZOS)

        buffer = io.BytesIO()
        image.save(buffer, format='JPEG', quality=quality, optimize=True)
        return base64.b64encode(buffer.getvalue()).decode('utf-8')
    except Exception as e:
        print(f"Error compressing image: {e}")
        return image_base64


def build_answer_section(
    code: str,
    output: Optional[str],
    content_limits: ContentLimits,
    include_output: bool = True,
) -> str:
    """Build model's complete answer section with code and optional execution output."""
    parts = []

    if code:
        if len(code) > content_limits.max_code_length:
            code = code[:content_limits.max_code_length] + "\n...[Code truncated]"
        parts.append(f"<|The Start of Code|>\n{code}\n<|The End of Code|>")

    if include_output and output:
        if len(output) > content_limits.max_output_length:
            output = output[:content_limits.max_output_length] + "\n...[Truncated]"
        parts.append(f"<|The Start of Execution Results|>\n{output}\n<|The End of Execution Results|>")

    return "\n\n".join(parts) if parts else "[No response found]"


def _build_screenshot_section(screenshot_base64: str, label: str, include_output: bool) -> str:
    """Build screenshot section placeholder text."""
    if not include_output or not screenshot_base64:
        return ""
    return (f"\n<|The Start of Assistant {label}'s Artifact Screenshot|>\n"
            f"{{SCREENSHOT_{label}}}\n"
            f"<|The End of Assistant {label}'s Artifact Screenshot|>")


def _get_image_content(screenshot_base64: str, image_settings: ImageSettings) -> Dict:
    """Get image content message format from base64 screenshot."""
    if not screenshot_base64:
        return {"type": "text", "text": "[No image output]"}

    compressed = compress_screenshot(
        screenshot_base64,
        max_size=image_settings.screenshot_max_size,
        quality=image_settings.screenshot_quality,
        enabled=image_settings.enable_screenshot_compression,
    )
    return {
        "type": "image_url",
        "image_url": {"url": f"data:image/png;base64,{compressed}"}
    }


def build_judge_messages(
    template: str,
    instruction: str,
    model_a_code: str,
    model_b_code: str,
    model_a_output: Optional[str],
    model_b_output: Optional[str],
    model_a_screenshot: Optional[str],
    model_b_screenshot: Optional[str],
    content_limits: ContentLimits,
    image_settings: ImageSettings,
    include_output: bool = True,
) -> List[Dict]:
    """Build complete judge messages with text and optional images.

    Args:
        template: Loaded prompt template string.
        instruction: User instruction.
        model_a_code, model_b_code: Code strings.
        model_a_output, model_b_output: Execution output strings.
        model_a_screenshot, model_b_screenshot: Base64 screenshot strings.
        content_limits: Content truncation settings.
        image_settings: Image processing settings.
        include_output: Whether to include execution results.

    Returns:
        List of message dicts for API call.
    """
    # Truncate instruction
    if len(instruction) > content_limits.max_instruction_length:
        instruction = instruction[:content_limits.max_instruction_length] + "...[Instruction truncated]"

    # Build answer sections
    answer_a = build_answer_section(model_a_code, model_a_output, content_limits, include_output)
    answer_b = build_answer_section(model_b_code, model_b_output, content_limits, include_output)

    # Build screenshot sections
    screenshot_a_section = _build_screenshot_section(model_a_screenshot, "A", include_output)
    screenshot_b_section = _build_screenshot_section(model_b_screenshot, "B", include_output)

    # Fill template
    text = template.replace("{INSTRUCTION}", instruction)
    text = text.replace("{ANSWER_A}", answer_a)
    text = text.replace("{ANSWER_B}", answer_b)
    text = text.replace("{SCREENSHOT_A_SECTION}", screenshot_a_section)
    text = text.replace("{SCREENSHOT_B_SECTION}", screenshot_b_section)
    text = text.replace("{VISUAL_A_SECTION}", "")
    text = text.replace("{VISUAL_B_SECTION}", "")

    # Build message content, handling screenshot placeholders
    content = []

    if "{SCREENSHOT_A}" in text:
        parts = text.split("{SCREENSHOT_A}")
        content.append({"type": "text", "text": parts[0]})
        content.append(_get_image_content(model_a_screenshot, image_settings))
        remaining = parts[1]

        if "{SCREENSHOT_B}" in remaining:
            parts = remaining.split("{SCREENSHOT_B}")
            content.append({"type": "text", "text": parts[0]})
            content.append(_get_image_content(model_b_screenshot, image_settings))
            content.append({"type": "text", "text": parts[1]})
        else:
            content.append({"type": "text", "text": remaining})
    elif "{SCREENSHOT_B}" in text:
        parts = text.split("{SCREENSHOT_B}")
        content.append({"type": "text", "text": parts[0]})
        content.append(_get_image_content(model_b_screenshot, image_settings))
        content.append({"type": "text", "text": parts[1]})
    else:
        content.append({"type": "text", "text": text})

    return [{"role": "user", "content": content}]
