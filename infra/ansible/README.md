# infra/ansible

Turns a fresh Ubuntu 24.04 server into the production cluster (ADR-008, ADR-014). Every playbook can
be run again safely, on this server or the next one.

| Playbook | What it does |
| --- | --- |
| `base` | Hostname, packages, the `ops` administrator, swap off, journal size, the provider's broken crontab |
| `hardening` | SSH for `ops` with a key only, firewall, fail2ban, daily security updates (reboots at 01:30 UTC when needed) |
| `k3s` | Single-node k3s, pinned, without servicelb; saves the kubeconfig to `~/.abtal/kubeconfig.yaml` |
| `argocd-bootstrap` | Argo CD, its read access to this repository, the Sealed Secrets key, the app of apps |

You need `uv` and `just`; Ansible itself runs through `uvx`, pinned in the `justfile`.

## First setup

1. `cp inventory.example.yml inventory.yml` and set the address and SSH port. It is git-ignored:
   visitors must only see Cloudflare's addresses.
2. Put your SSH key on the server for `root` and check that you can sign in.
3. Create Argo CD's read-only deploy key:
   ```sh
   mkdir -p -m 700 ~/.abtal
   ssh-keygen -t ed25519 -N '' -C argocd@abtal-prod -f ~/.abtal/argocd-deploy-key
   gh repo deploy-key add ~/.abtal/argocd-deploy-key.pub --title argocd@abtal-prod
   ```
4. Run, in order (add `--check --diff` to see the changes without making them):
   ```sh
   just server base -e ansible_user=root   # root only this once: it creates `ops`
   just server hardening                   # runs as `ops`, then removes root's SSH access
   just server k3s
   just server argocd-bootstrap
   ```
5. Copy `~/.abtal/sealed-secrets-key.yaml` to the password manager. Without it, the secrets in Git
   can't be opened on another server.

Then seal the secrets and set the domain (`deploy/README.md`). Until that is merged, Argo CD shows
`platform` and `abtal` as Degraded.

## Reaching the cluster

The Kubernetes API isn't open to the internet. Keep a tunnel open in one terminal:

```sh
ssh -p <port> -N -L 16443:127.0.0.1:6443 ops@<address>
```

and in another: `KUBECONFIG=~/.abtal/kubeconfig.yaml kubectl get applications -n argocd`.

## Locked out

Use the provider's VNC console as `root` with its password; it doesn't go through SSH. Remove
`/etc/ssh/sshd_config.d/00-abtal.conf`, or run `ufw disable`, then fix and run `hardening` again.
