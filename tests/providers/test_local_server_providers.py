"""vLLM, SGLang and llama.cpp must be reachable with a plain base URL."""

import pytest

from nanobot.config.schema import Config
from nanobot.providers.factory import make_provider
from nanobot.providers.registry import find_by_name


def _config(provider: str, model: str, **provider_cfg) -> Config:
    return Config.model_validate(
        {
            "agents": {"defaults": {"model": model, "provider": provider}},
            "providers": {provider: provider_cfg},
        }
    )


def test_llama_cpp_is_a_local_provider_with_default_port():
    spec = find_by_name("llama_cpp")
    assert spec is not None
    assert spec.is_local
    assert spec.default_api_base == "http://localhost:8080/v1"


@pytest.mark.parametrize("provider", ["vllm", "sglang", "llama_cpp"])
def test_model_name_is_sent_to_the_server_unchanged(provider):
    cfg = _config(provider, "Qwen/Qwen3-32B", apiBase="http://10.0.0.5:8000/v1")
    made = make_provider(cfg)
    assert made._request_model_name("Qwen/Qwen3-32B") == "Qwen/Qwen3-32B"


def test_vllm_without_api_base_is_refused_instead_of_calling_openai():
    cfg = _config("vllm", "my-model")
    with pytest.raises(ValueError, match="requires api_base"):
        make_provider(cfg)


@pytest.mark.parametrize("provider", ["sglang", "llama_cpp"])
def test_providers_with_default_port_need_no_api_base(provider):
    make_provider(_config(provider, "my-model"))
