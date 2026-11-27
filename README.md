# FlagGate

FlagGate is a release review tool for [Flagsmith](https://www.flagsmith.com/). It compares the environment defaults for the flags named in a release, records interactive approval of the exact plan, then reads both environments again before proceeding. A missing flag, expired approval, endpoint error, or change to the reviewed state blocks the release command.

## Run locally

Requires Python 3.10 or later. The tool uses only the standard library.

Open one terminal and start the loopback demo server.

```sh
python3 demo_server.py
```

In a second terminal, create an isolated working folder for the review artifacts and run the gate.

```sh
export FLAGGATE_STAGING_KEY=demo-staging
export FLAGGATE_PRODUCTION_KEY=demo-production
endpoint=http://127.0.0.1:8765/api/v1/flags/
python3 flaggate.py --endpoint "$endpoint" plan \
  --flag checkout_retry --flag checkout_timeout --out review.json
python3 flaggate.py approve review.json --out approval.json
python3 flaggate.py --endpoint "$endpoint" verify review.json approval.json
```

Type the challenge printed by the approval command while reviewing the displayed flags. The verification command returns exit code 0 if the current flags still match. To see an out-of-band change invalidate the existing approval, run the following against the demo server.

```sh
curl -fsS http://127.0.0.1:8765/demo/drift
python3 flaggate.py --endpoint "$endpoint" verify review.json approval.json
```

Run `python3 -m unittest -v` for the test suite. Restart the demo server to clear its fixture change. Choose fresh artifact names for each new plan.

## Use it with Flagsmith

Set the staging and production variables to the environment keys from your Flagsmith project and omit `--endpoint` to use Flagsmith Cloud. For self-hosting, pass the HTTPS `/api/v1/flags/` URL. FlagGate makes GET requests with the documented `X-Environment-Key` header. It needs no management token.

The gate sees the defaults returned by `/flags/`. Identity targeting, segment overrides, multivariate allocation, rollout percentages and change history are outside its scope. `value` means the remote value changed while the enabled state stayed the same. `toggle` means the enabled state changed. The digest still covers the value if both changed. Use the Flagsmith dashboard to inspect the actual configuration values before approving. Values and environment keys are omitted from output. Digests are fingerprints and do not protect low-entropy values from guessing. Keep review artifacts inside the release workflow.

The approval file is a local record for a trusted operator or protected CI approval job. It does not authenticate the author or enforce separate roles. Place CI credentials and artifact creation behind the team's review policy. Verification compares the API responses observed at the time of the check and cannot lock a remote environment or rule out edge-cache lag. FlagGate exits after verification. The release workflow decides what to do next.

### Verification performed

The official Flagsmith public example was queried using the environment key published on Flagsmith's homepage. End-to-end drift and approval were tested on the local fixture, with no remote flag writes.

### Hackathon

Toggle Wars, Track 02 · AI Agents and Feature Flags. The tool can be invoked from a release agent, with the approval step reserved for a human operator. Codex was used for implementation, testing and production of the demonstration.

[Flagsmith Flags API documentation](https://docs.flagsmith.com/integrating-with-flagsmith/flagsmith-api-overview)
