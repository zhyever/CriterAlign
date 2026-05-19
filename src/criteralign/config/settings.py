"""Typed configuration dataclasses and YAML loader."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import yaml


@dataclass
class ContentLimits:
    max_code_length: int = 20000
    max_instruction_length: int = 5000
    max_output_length: int = 3000
    reserved_tokens: int = 10000


@dataclass
class ImageSettings:
    enable_screenshot_compression: bool = True
    screenshot_max_size: Tuple[int, int] = (1024, 768)
    screenshot_quality: int = 70
    max_image_size: Tuple[int, int] = (1024, 1024)
    jpeg_quality: int = 85


@dataclass
class ModelConfig:
    model_id: str = ""
    api_type: str = "openai"  # litellm, openai, sglang, vllm
    context_limit: int = 128000
    min_request_interval: float = 1.0
    api_base: str = "http://localhost:30000/v1"
    custom_model_path: Optional[str] = None
    extra_headers: Dict[str, str] = field(default_factory=dict)


@dataclass
class DataPaths:
    bigcodereward: str = "code_benchmark/bigcodereward"
    preference_5k: str = "code_benchmark/bigcodearena-preference-5k"
    experiment_results: str = "code_benchmark/bigcodereward-experiment-results"
    results_dir: str = "results"
    outputs_dir: str = "outputs"


@dataclass
class Settings:
    content_limits: ContentLimits = field(default_factory=ContentLimits)
    image_settings: ImageSettings = field(default_factory=ImageSettings)
    model_mappings: Dict[str, ModelConfig] = field(default_factory=dict)
    data_paths: DataPaths = field(default_factory=DataPaths)

    def get_model_config(self, model_name: str) -> ModelConfig:
        return self.model_mappings.get(model_name, ModelConfig())


def load_settings(config_path: str = "src/criteralign/config/judge_model_config.yaml",
                  data_paths: Optional[DataPaths] = None) -> Settings:
    """Load settings from YAML config file."""
    config_file = Path(config_path)
    if not config_file.exists():
        print(f"Warning: Config file {config_path} not found, using defaults")
        return Settings(data_paths=data_paths or DataPaths())

    with open(config_file, 'r', encoding='utf-8') as f:
        raw = yaml.safe_load(f)

    # Parse content limits
    cl_raw = raw.get('content_limits', {})
    content_limits = ContentLimits(
        max_code_length=cl_raw.get('max_code_length', 20000),
        max_instruction_length=cl_raw.get('max_instruction_length', 5000),
        max_output_length=cl_raw.get('max_output_length', 3000),
        reserved_tokens=cl_raw.get('reserved_tokens', 10000),
    )

    # Parse image settings
    img_raw = raw.get('image_settings', {})
    image_settings = ImageSettings(
        enable_screenshot_compression=img_raw.get('enable_screenshot_compression', True),
        screenshot_max_size=tuple(img_raw.get('screenshot_max_size', [1024, 768])),
        screenshot_quality=img_raw.get('screenshot_quality', 70),
        max_image_size=tuple(img_raw.get('max_image_size', [1024, 1024])),
        jpeg_quality=img_raw.get('jpeg_quality', 85),
    )

    # Parse model mappings
    # Global override: VLLM_API_BASE env var redirects every vllm/sglang
    # entry's api_base. Useful when a single long-lived vLLM server runs
    # on a remote node and pipeline clients connect over the cluster
    # network (see scripts/sbatch_vllm_server.sh).
    api_base_override = os.environ.get('VLLM_API_BASE')
    model_mappings = {}
    for name, cfg in raw.get('model_mappings', {}).items():
        api_type = cfg.get('api_type', 'openai')
        api_base = cfg.get('api_base', 'http://localhost:30000/v1')
        if api_base_override and api_type in ('vllm', 'sglang'):
            api_base = api_base_override
        model_mappings[name] = ModelConfig(
            model_id=cfg.get('model_id', ''),
            api_type=api_type,
            context_limit=cfg.get('context_limit', 128000),
            min_request_interval=cfg.get('min_request_interval', 1.0),
            api_base=api_base,
            custom_model_path=cfg.get('custom_model_path'),
            extra_headers=cfg.get('extra_headers', {}) or {},
        )

    return Settings(
        content_limits=content_limits,
        image_settings=image_settings,
        model_mappings=model_mappings,
        data_paths=data_paths or DataPaths(),
    )
