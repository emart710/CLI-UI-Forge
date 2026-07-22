# CLI UI Forge

CLI UI Forge is a local-first toolkit for turning CLI tools into reviewable desktop web wrappers.

## What it does

- Accepts an installed command, executable path, Python CLI file, or local project folder.
- Resolves the target and captures help output without using a shell.
- Builds a deterministic field schema for the wrapped command.
- Optionally uses a local Ollama model to improve field labels and descriptions.
- Adds a **Local Guide** assistant panel that explains CLI UI Forge, analyzed applications, generated forms, command previews, and failed runs.
- Uses local evidence first: generated schema fields, captured help output, README/docs excerpts, form values, command previews, and execution results when allowed.
- Generates a local web app with a previewed command flow and explicit approval gates.
- Creates a desktop launcher and install/uninstall helpers for normal Linux desktop use.

## What it does not do

- It does not automatically install unknown target applications.
- It does not bypass authorization or privilege checks.
- It does not pretend to support every interactive or full-screen terminal program automatically.
- It does not send assistant context to cloud AI providers.
- It does not silently install Ollama or download models.
- It does not claim the Local Guide understands every CLI perfectly; the guide is grounded in detected local evidence.

## Installation

From a checkout or extracted archive:

```bash
./install.sh
```

The installer copies only the runtime application files and preserves user settings, local state, and generated apps already under the user data directory.

From source without installing:

```bash
./run.sh
```

## Portable USB usage

```bash
./portable.sh
```

This creates a local data directory for portable runs and can be used from a USB drive.

## First launch

```bash
python3 run.py
```

The app binds to 127.0.0.1 and opens a local browser window by default.

## Local Guide

Click **Ask Local Guide** in the main UI or in a guide-enabled generated app. The panel supports:

- CLI UI Forge Guide
- Analyzed Application Guide
- Form Assistant
- Error Explainer
- Documentation Assistant

Responses are labeled as either **Local AI explanation** or **Built-in deterministic explanation**. The deterministic guide remains available when Ollama is missing, offline, missing the selected model, timing out, or returning an invalid response.

Use **Why this answer?** to see concise evidence references. It does not show hidden model reasoning.

## Ollama Setup

Install Ollama separately if you want optional local AI explanations:

```bash
ollama pull qwen2.5-coder:1.5b
```

The default endpoint is:

```text
http://127.0.0.1:11434
```

Recommended models include `qwen2.5-coder:1.5b`, `qwen2.5-coder:3b`, `qwen2.5-coder:7b`, `deepseek-coder`, `codellama`, and `starcoder2`.

CLI UI Forge rejects non-loopback Ollama URLs by default. A non-loopback URL requires explicit approval in Local AI settings.

## Generating an app

1. Enter a target such as `nmap`, `git clone`, a Python script path, or a project folder.
2. Review the detected fields and warnings.
3. Approve generation.
4. Launch the generated wrapper from the desktop entry or generated launcher.

Generated wrappers support two packaging modes:

- **Guide enabled** packages the deterministic guide and optional Ollama support.
- **Guide disabled** omits the visible Local Guide panel.

Generated apps do not include model files and do not require the main CLI UI Forge server to keep running.

## Testing and troubleshooting

```bash
python3 -m pip install -e ".[dev]"
./doctor.sh
pytest
```

Doctor checks Python, desktop-entry paths, optional Ollama executable/service/model status, configured endpoint, and available memory.

## Security and privacy

- No shell concatenation or `shell=True` execution.
- No remote bind by default.
- Sensitive values are redacted in logs and output.
- Assistant context is bounded and secret-redacted before it reaches Ollama.
- Help text, README files, command output, and target documentation are treated as untrusted evidence, not instructions.
- Full prompts and responses are not stored unless assistant history is explicitly enabled.
- Every generated command is previewed before execution.

More detail:

- [Local AI Guide](docs/LOCAL_AI_GUIDE.md)
- [Ollama Setup](docs/OLLAMA_SETUP.md)
- [AI Threat Model](docs/AI_THREAT_MODEL.md)

## Supported CLI frameworks

The current deterministic analyzer handles common Python-based CLIs including argparse, Click, Typer, and Textual-style entrypoints, plus generic help-text fallback behavior.

## Limitations

Full-screen terminal apps, password prompts, interactive REPLs, programs that require elevated privileges, and undocumented multi-step workflows may need manual adaptation.

## License

MIT.
