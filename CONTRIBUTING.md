# Contributing to J.O.B.S.

Thanks for helping.

## Sign your commits (DCO)

Every commit needs a `Signed-off-by` line. By adding it you certify the [Developer Certificate of Origin 1.1](https://developercertificate.org/): you wrote the change, or have the right to submit it under this project's license.

```bash
git commit -s -m "Short description"
# adds: Signed-off-by: Your Name <you@example.com>
```

There is no CLA. You keep the copyright on your code and license it under AGPL-3.0-or-later.

## Code

* Comment for the next contributor: explain *why*, in plain English.
* Tests come with every feature (`cd core && python -m pytest -q`).
* Never weaken the fixed rules in the README, the encryption, or the local-only network checks.
* No telemetry, analytics or tracking libraries.

## Security issues

Please don't open public issues for security problems: report them privately, as [SECURITY.md](SECURITY.md) explains.
