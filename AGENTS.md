# Project Charis

Use `<prefix>: <message>` for every commit subject. For consistent attribution
statistics, agents should use their model name and version when known. Human
commits can use `USER`. Any nonempty label is accepted. Separate it from the
message with a colon and a space.

- `USER: some message`
- `Astra-6.2: added local secret scanning support`
- `Fable-5.2: updated contributor instructions`
- `Gemini-4-Neon: verified the commit hooks`

Follow [CONTRIBUTING.md](CONTRIBUTING.md) to install the hooks in each clone.
Fix rejected messages and secret findings before retrying.
