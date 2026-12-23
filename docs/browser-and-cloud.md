# Browser accounts and cloud inputs

## First login

The local launcher (`make dev`) starts FastAPI, a workflow worker, a monitoring
worker and a risk worker on one host. It selects `AEAI_AUTH_MODE=session` unless
you explicitly choose an authentication mode or enable token authentication.

1. Open [the app](http://127.0.0.1:8000/app/) and select **Have an invitation? Create account**.
2. Copy the single-use code from `.aeai-private/owner-invite.txt` in the repository root.
   Keep the code private. Only the first owner can redeem it.
3. Enter a username of 3–80 characters (letters, digits, period, underscore,
   @ or hyphen) and a password of 12–256 characters. The owner inherits the
   existing local organization and its first workspace. Existing runs stay in place.
4. Under **Settings**, use **Create invitation** for each new user. These codes
   expire after 24 hours. Each account gets a separate private organization with
   a default workspace. A new account cannot see the owner's runs or sources.
   Read the organization ID from Settings when granting cloud access.

Sign out under **Settings**. Sessions expire after eight hours. Browser tabs
in the same profile share a cookie. Use independent browser profiles for
simultaneous users. Session data and password verifiers live in
`.aeai-private/accounts.sqlite`. Keep this directory private, outside web and
input directories, and backed up separately from artifacts. Deleting it resets
account ownership. To change the location, set `AEAI_ACCOUNT_DIR` before launch.
Owner setup codes become invalid after use, even when the file remains on disk.

The local launcher binds to loopback. It is for trusted development hosts.
A user with OS access to the repository can read its files. Use the existing
token or OIDC modes for deployed services. Those modes require an authenticated
API client or identity gateway. The browser password form only serves session mode.
Starting Uvicorn directly or Docker Compose with `AEAI_AUTH_MODE=local` bypasses
browser authentication. Never expose that mode or run it against shared data.

Session API clients must keep the cookie from `POST /auth/login` and send
`X-AEAI-Client: workspace` on all mutations, including login. The React app
does this automatically. Metrics require an authenticated reader and show
only visible runs. For browser checks set `AEAI_TEST_USERNAME` and
`AEAI_TEST_PASSWORD` in your local shell for a dedicated test account.
Run `npm run test:ui` and `npm run test:investigations` from `frontend`.

## Enable cloud storage

Install the server dependencies with `.venv/bin/python -m pip install -e '.[cloud-inputs]'`.
The Docker image also installs this extra. Configure the API and monitoring
worker with server identities that have read access only to the intended objects.

| Provider | Reference | Server credentials |
| --- | --- | --- |
| Amazon S3 | `s3://bucket/reports/file.csv` | Boto3 credential chain, for example an IAM role or AWS profile |
| Google Cloud Storage | `gs://bucket/exports/file.csv` | Application Default Credentials and a Google Cloud project |
| Azure Blob Storage | `az://account/container/data/file.csv` | DefaultAzureCredential, for example a managed identity with Storage Blob Data Reader |

Export the approved folder prefixes before starting the stack. Replace the
example names. The top-level key is an organization ID, the next key is the
workspace ID. Each prefix must end with a slash.

```sh
export AEAI_CLOUD_ROOTS='{"local-org":{"default":["s3://my-bucket/reports/","gs://my-exports/finance/","az://myaccount/reports/data/"]}}'
make dev
```

Without a matching prefix the server refuses the read before contacting the
provider. Keep credentials, connection strings, SAS tokens and signed URLs out
of the configuration and the UI. Restart the API and monitoring worker after a
configuration change. The application does not list arbitrary buckets.

- For one investigation use **New investigation → Choose data → Cloud storage**,
  select a provider and enter a direct object URI.
- For reuse use **Data Sources → Register dataset → Cloud storage**. Registration
  validates the reference and the approved prefix. Actual object access is checked
  when a run starts. Choose **Registered source** to reuse it in an investigation.
- For scheduled reads select a registered cloud source under **Monitoring**.
  Schedules start paused. The monitoring worker must share the catalog and cloud
  configuration with the API. The older direct S3 schedule option remains
  owner-only in session mode and uses `AEAI_MONITOR_S3_ALLOWED_BUCKETS`.
- The API also accepts a cloud URI in `POST /runs` as `dataset_uri`.
  A read failure stops creation before a run is queued.

Each read accepts one nonempty UTF-8 CSV up to 50 MiB. Object names use simple
letters, digits, spaces and common filename punctuation. A snapshot is copied
to the configured artifact store for reproducible processing. Apply appropriate
access and retention rules to that store as well as to the original bucket.
Scheduled checks can skip unchanged content using its SHA-256 fingerprint.
Invited accounts can use the two example CSVs, approved cloud prefixes or
local CSVs under `data/<their-organization-id>/`. Only a trusted local owner
should manage server paths and connector installations.
