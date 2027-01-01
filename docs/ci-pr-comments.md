# PR impact comments with GitHub Actions

Save this workflow as `.github/workflows/featuregraph-impact.yml`. It updates one comment per pull request. Fork and Dependabot PRs still produce a downloadable report, since their tokens generally cannot write comments.

The read-only job checks out the PR head with full history. A soft reset to the merge base leaves the head's files staged, including new files. The scan writes its index after the reset, so those generated files stay out of the staged diff. Use this reset only in a disposable checkout.

Review the file diff alongside the report. The pinned CLI maps staged changes using pre-edit line numbers, so a newly added file can appear in Git's diff without matching an indexed feature.

```yaml
name: FeatureGraph impact
on:
  pull_request:
    types: [opened, synchronize, reopened]

concurrency:
  group: featuregraph-impact-${{ github.event.pull_request.number }}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  report:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          fetch-depth: 0
          persist-credentials: false
      - uses: actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065 # v5
        with:
          python-version: '3.12'
      - run: python -m pip install "git+https://github.com/Pakheria/featuregraph.git@63b823588e5fd0abfd3492d8c23558ea8ce47756"
      - name: Build Markdown report
        env:
          BASE_SHA: ${{ github.event.pull_request.base.sha }}
        run: |
          merge_base=$(git merge-base "$BASE_SHA" HEAD)
          git reset --soft "$merge_base"
          featuregraph scan --quiet
          featuregraph impact --diff --staged --markdown > "$RUNNER_TEMP/impact.md"
      - uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02 # v4
        with:
          name: featuregraph-impact
          path: ${{ runner.temp }}/impact.md
          if-no-files-found: error

  comment:
    needs: report
    if: github.event.pull_request.head.repo.full_name == github.repository && github.actor != 'dependabot[bot]'
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
    steps:
      - uses: actions/download-artifact@d3f86a106a0bac45b974a628896c90dbdf5c8093 # v4
        with:
          name: featuregraph-impact
          path: ${{ runner.temp }}/report
      - uses: marocchino/sticky-pull-request-comment@773744901bac0e8cbb5a0dc842800d45e9b2b405 # v2
        with:
          header: featuregraph-impact
          path: ${{ runner.temp }}/report/impact.md
```

Only the comment job can write to the PR. It reads the Markdown as data without checking out or executing PR code. Keep the header stable so subsequent pushes update the same comment. Review the pinned action and CLI commits when updating them.
