# SentinelOps dashboard (Flutter Web)

Incident list, incident details, investigation launch, results and agent
traces, all read from the local SentinelOps API (`/api/v1`).

```bash
flutter pub get
flutter run -d chrome --web-port 8080   # the API allows this origin through CORS
flutter analyze && flutter test
```

Layout:

- `lib/core`: config (`SENTINELOPS_API_URL`), the HTTP client and safe JSON reading.
- `lib/models`: typed API models. `lib/data`: the repository the screens use.
- `lib/state`: a small `ChangeNotifier` loader. `lib/widgets`: shared widgets.
- `lib/core/routes.dart`: named routes; the URL names the incident or run on screen.
- `lib/features`: dashboard, incident (launch with an idempotency key), and
  investigation (`RunMonitor` polling, result, trace).
- `test/fixtures`: real API responses, validated against the backend schemas.

See `../docs/LOCAL_DEVELOPMENT.md` for the full local setup.
