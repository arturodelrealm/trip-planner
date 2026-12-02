# Test identities

The seed creates four users: an organizer, an editor, a viewer, and an outsider (nonparticipant). They sign in through the minimal login form (`POST /auth/login`) with demo usernames and passwords defined in the seed data and listed in the README. These are demo values for the local environment, not secrets.

- Use these identities for manual checks and tests; add a new one only when a role combination is missing
- Tests obtain session tokens through the login endpoint or a test helper that creates sessions; never hardcode token strings
- Never reuse demo credentials outside the local environment
- Real API keys (for example `LLM_API_KEY`) go only in `.env`, which is never committed
