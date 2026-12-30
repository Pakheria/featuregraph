# PR impact comments with GitHub Actions

This example posts or updates a single Markdown impact report on same-repository pull requests. Initialize FeatureGraph in the repository first, then save the workflow below as `.github/workflows/featuregraph-impact.yml`.

The checkout is soft-reset to the merge base, leaving the PR head in the index and worktree. The staged diff therefore includes new files. Scanning afterward does not change the staged diff.

Fork PRs are skipped because their `pull_request` token is normally read-only. Do not use `pull_request_target` to run untrusted PR code with a write token.

```yaml
name: FeatureGraph impact
on:
  pull_request:
    types: [opened, synchronize, reopened]
permissions:
  contents: read
  pull-requests: write
jobs:
  impact:
    if: github.event.pull_request.head.repo.full_name == github.repository
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          fetch-depth: 0
          persist-credentials: false
      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'
      - run: python -m pip install "git+https://github.com/Pakheria/featuregraph.git@9ff0481"
      - name:  Build impact report
        env:
          BASE_SHA: ${{ github.event.pull_request.base.sha }}
        run: |
          git reset --soft "$(git merge-base "$BASE_SHA" HEAD)"
          featuregraph scan --quiet
          featuregraph impact --diff --staged --markdown > "$RUNNER_TEMP/impact.md"
      - uses: marocchino/sticky-pull-request-comment@v2
        with:
          header: featuregraph-impact
          path: ${{ runner.temp }}/impact.md
```

The install uses the commit that added Markdown output. Replace it with a released version that supports `--markdown`; pin actions to reviewed full commit SHAs for your repository.
