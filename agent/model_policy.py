"""DeepSeek models available to the runtime and the model registry."""

DEEPSEEK_MODEL = "deepseek-flash"
PROJECT_MODELS = (DEEPSEEK_MODEL, "kimi-k3", "qwen3.8-max")


def is_deepseek_pro(model: str) -> bool:
    parts = model.strip().lower().rsplit("/", 1)[-1].split("-")
    return parts[0] == "deepseek" and "pro" in parts


def check_deepseek_model(model: str) -> str:
    if is_deepseek_pro(model):
        raise ValueError("DeepSeek Pro is disabled. Select deepseek-flash.")
    return model
