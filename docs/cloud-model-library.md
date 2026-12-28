# Private cloud model library

The web Settings page includes a private GGUF model library with a **5 GiB quota per signed-in account**. Model binaries are stored in a non-public Supabase Storage bucket. The browser never receives the Supabase service-role key, and API requests derive the account owner from Jarvis's authenticated session rather than accepting an owner ID from the client.

## Server secrets

Add these environment variables to the Jarvis backend deployment:

- `SUPABASE_URL`: the Supabase project URL.
- `SUPABASE_SERVICE_ROLE_KEY`: the server-only service-role key. Never add this value to a `VITE_*` variable or frontend build secret.
- `OPENJARVIS_CLOUD_MODEL_BUCKET`: optional bucket override; defaults to `private-model-library`.

The existing frontend anon key is not sufficient for private server-side model storage. Keep the service-role key only in the backend environment.

## Database and bucket setup

Apply `supabase/migrations/20261228000000_private_cloud_model_library.sql` in the Supabase SQL editor. It creates the private metadata table, disables direct anon/authenticated table access, configures a private bucket with a 5 GiB per-file ceiling, and adds an atomic per-account quota reservation function.

The project must also have at least 5 GiB of storage capacity available in its Supabase plan. The migration cannot increase the provider plan's total capacity. Supabase may impose plan-level file size and total storage limits below the Jarvis quota.

## Behavior and boundaries

- Only public, non-gated Hugging Face GGUF files are eligible.
- Model IDs, file names, paths, and exact upstream file sizes are checked server-side.
- Downloads are streamed from Hugging Face to private storage; the UI does not send model bytes into chat history.
- The 5 GiB quota counts pending and completed files. Deleting a stored file removes its private object and metadata, freeing the recorded space.
- A cloud copy is storage only; it does not install Ollama on the user's browser/device and does not make the model available for inference by itself.
- Chat/settings sync continues using the existing account-scoped database and is separate from this model-file quota.
- If secrets or the SQL migration are missing, the UI reports that cloud storage is not configured instead of silently falling back to public or local storage.
