# Providers

## ChatGPT

```sh
habibi login chatgpt
habibi accounts chatgpt
habibi models chatgpt
habibi --provider chatgpt
```

Sign in through OpenAI and allow **Use your ChatGPT plan**. If you declined,
`habibi login chatgpt --consent` requests permission again. For another profile,
run `habibi login chatgpt work`. A successful login selects that profile.
Restart open sessions after switching. `habibi logout chatgpt work` attempts
revocation and clears the profile's local tokens.

Habibi uses OpenAI's [Sign in with ChatGPT flow](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
and the [Responses API](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference).
Model availability comes from your account. Check [usage and limits](https://chatgpt.com/settings/usage).
The old Rust Codex credentials are separate. `openai` and `codex` are accepted
as aliases for `chatgpt`. The optional `codex-app` backend is for legacy
`.bloodlog` threads and requires a signed-in Codex executable.

In an interactive terminal, Habibi opens the browser and prints a sign-in URL.
Set `HABIBI_NO_BROWSER=1` to open it manually. If loopback redirection fails,
paste the complete callback URL only into the waiting private prompt. Never
share the URL, callback or token file.

## Claude

```sh
habibi login claude
habibi models claude
habibi --provider claude
```

Claude subscription access is experimental and subject to provider terms.
`models claude` shows bundled choices. Use `/model` to set a custom ID.
Credentials are shared with earlier Habibi versions; `habibi logout claude`
clears the local login.

## Ollama

```sh
habibi models ollama
habibi --provider ollama --model qwen3:8b
```

Start Ollama and choose an installed model with tool support. This is the
default provider for a fresh installation. The default URL is
`http://127.0.0.1:11434`. Override it with `--ollama-url URL` or `OLLAMA_HOST`
including the URL scheme. Only connect to a trusted server: it receives
conversation history, tool definitions and results.
