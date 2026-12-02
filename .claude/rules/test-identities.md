# Test identities

The seed creates four users with static demo bearer tokens: an organizer, an editor, a viewer, and an outsider (nonparticipant). Their names and tokens live in the seed data and in `.env.example`; they are demo values, not secrets.

- Use these identities for manual checks and tests; add a new one only when a role combination is missing
- Never reuse demo tokens outside the local environment
- Real API keys (for example `LLM_API_KEY`) go only in `.env`, which is never committed
