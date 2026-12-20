# managedrules

PKI Studio maintains shared GitHub Actions for browser releases and templates for product-specific rules here.

The six [Family Browser products](https://github.com/pkistudio/family-browser) call the release workflows and actions at pinned revisions. Rule synchronization is separate. [No product currently receives synchronized rules](#managed-repositories).

## Publishing a browser app

[PKI Studio Pages and Releases](docs/pages-release.md) is an opt-in reusable GitHub Actions workflow. Each product builds and tests its own site. The optional [stage-pages action](actions/stage-pages/action.yml) prepares multi-file Node projects. The workflow deploys the site and verifies every public file. A version increase on the default branch also publishes the downloads. Projects with an existing public package can opt into [verified npm publishing](docs/npm-release.md) after the release. Existing product pins and rule synchronization are unaffected.

## Layout

- `rules/prompts/`: shared prompt files copied to product repositories under `.github/prompts/`.
- `rules/instructions/`: shared instruction files copied to product repositories under `.github/instructions/`.
- `rules/workflows/`: bootstrap workflow templates that product repositories can copy once and own.
- `profiles/`: release profiles retained for reference.
- `manifests/`: per-repository file mappings and sync settings.
- `scripts/sync-managed-rules.mjs`: sync script that compares target files and opens a PR when differences exist.

## Product Wiki Source

Product repositories should keep Wiki-facing release notes, page update instructions, or draft page content under `wikisrc/`.

Recommended layout:

```text
wikisrc/
  <version>/
    <WikiPageName>.md
```

When a product change requires a Wiki update, add the matching `wikisrc/` entry in the same product repository PR as the code or documentation change. During the Wiki publication checkpoint, inspect `wikisrc/` first and use those versioned entries to update the separate Wiki checkout. The Wiki commit remains separate from the product repository commit, but the required update source is versioned with the product change.

## Managed Repositories

Rule sync ended on 2026-12-20 for the repositories below. Their product-side sync workflows are disabled. The manifests and profiles remain at their original paths for reference.

| Former sync target | Successor |
|---|---|
| [pkistudiojs](https://github.com/pkistudio/pkistudiojs) | [DerEditor](https://github.com/pkistudio/dereditor) |
| [certgadgets](https://github.com/pkistudio/certgadgets) | [X.509 Gadgets](https://github.com/pkistudio/x509gadgets) |
| [pvkgadgets](https://github.com/pkistudio/pvkgadgets) | [Key Gadgets](https://github.com/pkistudio/keygadgets) |
| [asn1instancebuilder](https://github.com/pkistudio/asn1instancebuilder) | [DER Builder](https://github.com/pkistudio/derbuilder) |
| [asn1defsifter](https://github.com/pkistudio/asn1defsifter) | [ASN.1 Resolver](https://github.com/pkistudio/asn1resolver) |

With `syncEnabled: false`, both normal and dry runs exit successfully before accessing the target checkout. They create no files, branches, commits or PRs. Manifests without this field keep their original behavior. Use an unquoted boolean when setting it. Older revisions may predate this check, so keep the five product-side sync workflows disabled.

## Versioning

This repository uses Git tags for versioning. It is not published as an npm package.

- For repositories that opt into rule sync, the default source is `main`.
- Create annotated tags such as `v0.1.0` at stable rule snapshots.
- Record notable changes in `CHANGELOG.md` before tagging.
- Product repositories may sync from `main`, a tag, or a specific commit by setting `managedrules_ref` in their workflow dispatch.

Recommended tag categories:

- `rules`: prompt or instruction changes.
- `profiles`: product release profile changes.
- `sync`: manifest, workflow bootstrap, or sync script changes.

Create and push a release tag with:

```sh
git tag -a v0.1.0 -m "managedrules v0.1.0"
git push origin main v0.1.0
```

## Dry Run

For a future opt-in, replace `PRODUCT` with the enabled manifest's repository name. Compare the checkout without changing files:

```sh
node scripts/sync-managed-rules.mjs \
  --manifest manifests/PRODUCT.yml \
  --target-dir ../PRODUCT \
  --dry-run
```

The script exits with code `1` when differences are found during a dry run. This makes it usable as a drift check in CI.

## Open A Sync PR From A Product Checkout

Run the script without `--dry-run` to create a branch, commit synchronized files, push the branch, and open a PR:

```sh
node scripts/sync-managed-rules.mjs \
  --manifest manifests/PRODUCT.yml \
  --target-dir ../PRODUCT
```

Requirements:

- Node.js
- `git`
- GitHub CLI (`gh`) authenticated with permission to push branches and create PRs

## Product Repository Workflow

Only repositories opting into rule sync need a `.github/workflows/sync-managed-rules.yml`. The template is in `rules/workflows/sync-managed-rules.yml`. Publishing via the shared actions does not require it.

That workflow checks out both the product repository and `pkistudio/managedrules`, then runs the sync script with the product repository's manifest. It can be run manually, optionally against a specific `managedrules_ref`, and also runs weekly.

The manifests intentionally do not sync workflow files. After bootstrap, the workflow belongs to each product repository. Managed rule sync PRs update prompts, instructions, and `.github/release-profile.md` only.
