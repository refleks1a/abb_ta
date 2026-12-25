# Deploy to Google Cloud Run and Neon

> **Not run on the real services.** The app is demonstrated locally with Docker Compose. These
> scripts were tested against a throwaway database and a stand-in for `gcloud`, so expect to fix
> details on a first real run. Google Cloud needs a billing account with a card.

The app runs on free plans: Cloud Run for the three containers, [Neon](https://neon.com) for
PostgreSQL. What it costs beyond them is OpenAI, about $0.40 per 1,000 answers. Why these two:
[decision log](../DECISION_LOG.md).

```text
browser ──► abb-api (public)  ──identity token──►  abb-rag (private, one instance)
               │                                     │  ▲
               │                                     │  └── abb-refresh (job, started per refresh)
               └────────── Neon: schema `app` ───────┴──── schema `rag`
```

## Once

1. **Neon:** create a project in AWS Europe (Frankfurt), PostgreSQL 17. Copy the connection
   string of the owner, the *direct* one, without `-pooler` in its host.
2. **Google Cloud:** create a project with billing, apart from the Firebase project, which
   would otherwise leave its free plan. Set a budget with a spend cap.
3. **Tools:** Docker, `psql`, and the [gcloud CLI](https://cloud.google.com/sdk/docs/install),
   signed in with `gcloud auth login`.
4. **Settings:** `cp deploy/settings.example deploy/.env.deploy` and fill it in. Git ignores it.

```bash
deploy/database.sh      # roles, schemas and pgvector on Neon; writes both passwords to secrets
deploy/deploy.sh        # builds the images, then creates or updates everything
```

`deploy.sh` prints the app's address. Add it to Firebase (Authentication > Settings >
Authorized domains), or signing in is refused there. Then sign in as an operator and press
**Refresh from ABB**, or upload an export.

Run `deploy.sh` again for a new version. Both scripts can be repeated.

## Settings that differ from Compose

| Setting | Why |
|---|---|
| `abb-rag` has at most one instance | On start it marks unfinished indexing as failed, which would hit another instance's work |
| `abb-rag` keeps its CPU between requests | Indexing goes on after the upload was answered |
| `RAG_REFRESH_JOB` | A click starts a Cloud Run job, instead of a worker that is always waiting |
| `RAG_KEEP_SNAPSHOTS=2` | Neon's free plan holds 1 GB. Two snapshots, and a third while it is indexed, take about 730 MB. Older ones keep only what was cited |
| `APP_RAG_IDENTITY`, `REFRESH_IDENTITY` | Google refuses calls to a private service without an identity token |
| `APP_TRUSTED_PROXIES=1` | The caller's address is the last one in `X-Forwarded-For`, for the usage limits |
| `APP_QUESTIONS_…`, `APP_FILES_…` | Usage limits; see `settings.example` |
