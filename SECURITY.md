# AMOR account and credential boundaries

Sessions use random opaque tokens in HttpOnly cookies. The database stores keyed digests of the tokens. Writes to authenticated routes require a session-bound CSRF token. Login and registration validate the origin of browser requests. The Next.js proxy forwards session cookies and CSRF headers to the configured backend and sends provider secrets only in the validation request body.

Credential rows contain AES-256-GCM ciphertext, a random 96-bit nonce, and an encryption version. Authenticated data binds ciphertext to its owner, credential ID, type, and provider. Workers resolve a credential by owner and versioned record ID immediately before a provider request. LangGraph receives adapters in runtime context and uses no persistent checkpoints. Account deletion cascades through credentials, sessions and research records.

Hosted models and Tavily process requests through the selected user's accounts. Public runs never use deployment-level model or Tavily keys. Public academic retrieval remains available under the applicable service quotas. The local compatibility mode is limited to development.

Existing SQLite runs retain a null owner after migration. They stay outside authenticated history until a local operator explicitly assigns them to an account. Back up the database before migration. Deploy a single backend process for the in-process rate limiter and job queue.
