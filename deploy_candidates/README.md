# deploy_candidates/

Built trees that are ready to be deployed, before they are deployed.

Each candidate is one directory:

    <label>/public/        the tree itself (on disk, not in git)
    <label>/manifest.json  every file with its sha256, plus the gate results
    <label>/gates/         the gate output of the build
    <label>/README.md      what it is and how it was built

Nothing in here has been deployed or pushed. A candidate is built with:

    bash scripts/build_data_only_candidate.sh <base commit> <label>

The base commit decides the STRUCTURE of the tree and the data in the
working tree decides its NUMBERS, so a candidate can carry new data
without carrying any unapproved change to the site.

The tree itself is not in git on purpose: it is ~80MB of generated pages
and the repository is public. The manifest is what goes into git, so the
tree can be checked byte for byte against what was reviewed - and
rebuilt, byte for byte, from the recipe above.
