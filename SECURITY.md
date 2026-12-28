# Security policy

This repository is an engineering demonstration, not an internet-facing service. The gateway listens on loopback by default. Place deployments behind a hardened reverse proxy and require authentication; do not expose the local server directly.

Do not publish API keys, private prompts, production logs or customer data in issues. For a suspected security problem, use GitHub's private vulnerability reporting if enabled; otherwise contact the maintainer privately via the contact information on their GitHub profile. Include the affected commit, minimal synthetic reproduction and impact.

The project validates request size and framing, authentication, upstream endpoint configuration and response size, and bounds the inference queue and listener connections. An uncooperative provider or malicious local client can still exhaust resources. Real-provider compatibility, public deployment and independent penetration testing are not claimed.
