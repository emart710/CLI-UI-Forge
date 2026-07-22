# Third-party approach

CLI UI Forge does **not** copy or vendor the source code of Gooey, Trogon, Gradio, Streamlit, Textual, Ollama, or PyInstaller.
It implements an independent standard-library core and may interoperate with separately installed tools through documented APIs.

Relevant upstream projects and licenses should be reviewed before adding them as dependencies:

- Trogon / Textual: MIT
- Gooey: MIT
- Gradio: Apache-2.0
- Streamlit: Apache-2.0
- Ollama: consult the current upstream repository and each model's license
- PyInstaller: GPL-2.0-or-later with an exception for bundled applications; consult upstream terms

Generated wrappers do not grant permission to redistribute the wrapped tool. The wrapped application's own license remains controlling.
