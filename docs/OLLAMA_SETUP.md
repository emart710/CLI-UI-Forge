# Ollama Setup

Ollama is optional. CLI UI Forge works without it by using deterministic explanations.

## Install A Model

Install Ollama from the Ollama project, then pull the default small model:

```bash
ollama pull qwen2.5-coder:1.5b
```

Other supported model names include:

- `qwen2.5-coder:3b`
- `qwen2.5-coder:7b`
- `deepseek-coder`
- `codellama`
- `starcoder2`

Do not copy model files into generated apps. Generated apps use the local Ollama service when it is already installed.

## Endpoint

The default endpoint is:

```text
http://127.0.0.1:11434
```

CLI UI Forge rejects external hosts by default. Use a non-loopback URL only when you explicitly approve it in Local AI settings and understand where assistant context will go.

## Doctor

Run:

```bash
./doctor.sh
```

Doctor reports:

- Ollama executable
- Ollama service
- Installed models
- Configured model
- Local endpoint
- Available memory

If the model is missing, CLI UI Forge still works. Install the optional model only when you want natural-language Local AI explanations.

## Troubleshooting

- If the service is not reachable, start Ollama and retry.
- If the model is missing, run `ollama pull qwen2.5-coder:1.5b`.
- If responses time out, increase the request timeout or choose a smaller model.
- If an answer falls back to deterministic mode, check the warning text and **Why this answer?** evidence.
