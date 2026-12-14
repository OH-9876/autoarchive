# autoarchive

The scheduled GitHub Actions workflow snapshots the Scratch profiles for the
configured accounts and publishes their publicly listed projects to GitHub
Pages. Each project page includes its thumbnail, title, description,
instructions, complete public comment threads, and a downloadable `.sb3`
archive containing the Scratch project JSON and referenced media assets.

The project archive is linked from the Pages homepage and from each profile
archive. To change the accounts, update the `usernames` list in
`.github/workflows/archive.yml` and the default list in
`scripts/archive_projects.py`. The workflow fails rather than publishing a
partial project archive if any listed project cannot be fetched completely.
