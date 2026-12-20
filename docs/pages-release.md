# Deploy a PKI Studio browser app and publish downloads

Use this workflow for public GitHub.com repositories that serve a static site on GitHub Pages. Each product builds and tests its own app. The shared workflow packages data, deploys Pages and manages releases in the **calling product repository**. It cannot publish to other products.

## Adopt the workflow

1. Set **Settings → Pages → Build and deployment → Source** to **GitHub Actions**. Permit the default branch in the product's `github-pages` environment. Keep any required reviewers.
2. Start with the [caller template](../rules/workflows/pages-release.yml) or adapt the product's existing Pages workflow. Keep the product's normal build and checks. Use a single deploy path. Do not leave an older release job creating the same tags.
3. Pin `uses: pkistudio/managedrules/.github/workflows/pages-release.yml@…` to the reviewed 40-character commit from this repository. The shared workflow uses the called workflow's [job identity](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#job-context) to check out its own code at that revision. A newer commit here does not change existing callers.
4. Set `product` to a portable download stem. Use `standalone: true` only for a self-contained HTML app. Set `tag-prefix: ''` for products that tag releases as `1.2.3`. The default is `v1.2.3`. Adapt the version source and default branch filter if necessary.
5. Open a PR and inspect the `pki-downloads-*` artifact. Run the product's acceptance tests and review all staged material for public distribution. A version bump merged into the default branch is the product's release authorization. Only adopt this policy where that is the desired approval process.

No PAT, extra secrets, write-enabled fork builds or repository-wide default write permissions are required. The caller grants an upper bound for the reusable workflow. The packaging job has read access. Only deployment receives Pages and OIDC write access. Only the release job receives `contents: write`. It runs the pinned publishing code without executing product code. Check organizational action allowlists and tag rules if the relevant job is denied. The shared Pages workflow alone does not publish to npm, Wiki or WordPress. To publish an existing package after a verified release, follow the [npm extension](npm-release.md). Events created with `GITHUB_TOKEN` do not generally start additional workflows.

## Multi-file Node sites

Check out the full history (`fetch-depth: 0`) without persisted credentials. After the product checks and static build, call [stage-pages](../actions/stage-pages/action.yml) in the read-only job. Pin it to the same reviewed commit as the shared workflow.

```yaml
- name: Stage the tested site
  id: stage
  uses: pkistudio/managedrules/actions/stage-pages@FULL_COMMIT_SHA
  with:
    site: dist
    base-sha: ${{ github.event.before || github.event.pull_request.base.sha || '' }}
```

Expose the step outputs `version`, `previous`, `sha` and `artifact-id` as job outputs. Pass them to `version`, `previous-version`, `index-sha256` and `artifact-id` in the workflow call. Leave `standalone` false. Use `tag-prefix: ''` for a bare version.

The action reads the committed package version and checks both root version fields in the lockfile. It reads the previous version from Git. The public subdirectory must be self-contained and must include `index.html`. The offline ZIP keeps its layout, adds loopback server instructions and includes the project's root `LICENSE` when present. The extra files stay out of Pages.

## Product input

Pass the immutable artifact ID from `actions/upload-artifact` in the same run, plus the SHA-256 of the **tested** `site/index.html`. Upload the contents of a clean staging directory with the following layout. Only `site/index.html` is required.

| Input | Result |
| --- | --- |
| `site/` | The only files sent to Pages. Multi-file sites keep their layout in the offline ZIP. |
| `offline/` | Extra offline files such as a user guide. |
| `samples/` | Included in the offline ZIP and also packaged in a separate samples ZIP. |
| `benchmarks/` | Optional separate ZIP for large fixtures. |
| `assets/` | Optional flat, individually downloadable files. |
| `notes.md` | Optional product-specific Markdown added before the list of downloads and GitHub-generated changes. |

Use explicit public files. Do not include signing keys or private inputs. Hidden paths, symlinks, unsafe filenames and collisions are rejected. A standalone site must contain exactly one `index.html`. This is also published as `<product>.html`. Each archive has an internal `SHA256SUMS.txt`. A separate manifest covers every download. The workflow returns `page-url` and, when published, `release-url`.

## When a release happens

| Trigger | Result |
| --- | --- |
| PR | Build and inspect the ZIPs. No Pages deployment or release. |
| Push to the default branch, same version or no prior version | Deploy Pages and compare the live root URL and every public file with the tested build. |
| Push to the default branch, higher stable version | Deploy and check Pages, create a draft for that exact commit, verify uploads, publish a version-only release and check every public download. |
| Manual run on the default branch | Leave the version blank for Pages only. Enter the exact current X.Y.Z without a prefix to retry a release. |
| Any other branch or event | No publication. |

Supply the version from the built revision and the previous version from the push's **before** SHA. A PR can use its base SHA. Stable versions are numeric X.Y.Z. The workflow checks the current default branch tip before deployment and again before publication. Concurrent deployments for one branch are serialized.

## Recovery

- Fix a failing test or package check before merging. A failed deployment or a mismatch in any public file blocks release creation. The verifier retries stale or unavailable files to allow for cache propagation.
- If an upload fails, re-run failed jobs while the source is current. A matching bot-owned draft resumes only missing assets. A published release is verified again without edits. A different commit, an existing foreign tag or draft, or altered assets stop the job.
- If the branch moved, use the latest run. If the version bump was superseded by a same-version push, explicitly dispatch the current release version after checking the new build. Resolve conflicting drafts manually. Never move a published tag.
- If public download verification fails after publication, the release remains visible. Retry verification. For incorrect published content, prepare a new version.
- `python3 -m unittest discover -s tests -v` exercises the packaging and release lifecycle offline. The shared repository's PR check runs a multi-file example through the reusable workflow without deploying it.
