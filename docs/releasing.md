# Draft a GitHub release from a version tag

`.github/workflows/release-draft.yml` (**Draft release from version tag**) runs
when a tag `vX.Y.Z` is pushed. The tag is three numeric components with no
suffix. The workflow checks the tagged commit and the version sources, builds
the mod ZIP, then creates a **draft** GitHub Release with that ZIP attached.
A person publishes that draft. Publishing is what starts
[the Nexus workflow](nexus-publishing.md), which still waits for approval.

The workflow leaves a release that already exists for the tag unchanged,
including a draft you have edited. It does not upload a new ZIP onto that
release, and it never publishes.

## Checks

The tagged commit must already be on the default branch. Merge first, then tag
that commit.

The tag's `X.Y.Z` must equal the version sources the repository already keeps
together:

| Source | What must match |
|---|---|
| `src/TurnBasedPartyAI/Info.json` | `Version` |
| `src/TurnBasedPartyAI/TurnBasedPartyAI.csproj` | `<Version>` |
| `docs/nexus-description.bbcode` | the text `Version X.Y.Z` and the file name `TurnBasedPartyAI-X.Y.Z.zip` |
| `CHANGELOG.md` | a nonempty section headed `## X.Y.Z - YYYY-MM-DD` |

The draft notes are that changelog section, heading included. They are English
only. The workflow does not read or add another language.

## Title and prerelease flag

The title starts with `DisplayName` from `Info.json`. That name is
`Turn-Based Party AI` today.

A version before 1.0.0, whose first component is 0, is a prerelease. The title
is `Turn-Based Party AI X.Y.Z (Early preview)`. The published `v0.0.1` release
uses that title and is a prerelease; the workflow follows the same rule for
every `0.Y.Z` tag, including `0.2.0`.

A version `1.0.0` or later is not a prerelease. Its title is
`Turn-Based Party AI X.Y.Z`, with no preview suffix.

The workflow sets the title and the flag only when it creates the draft.

## Reference assemblies

The runners do not have the game. Both this workflow and the **Build the mod**
job in `.github/workflows/ci.yml` compile against stripped reference assemblies
in the private repository `Acture/wotr-reference-assemblies`. That repository
stays private. It must not be made public or redistributed. It exists only so
this repository's Actions can compile the mod.

The workflows check out tag `wotr-2.7.0` with
`ssh-key: ${{ secrets.WOTR_REFS_DEPLOY_KEY }}` and `persist-credentials: false`.
`WOTR_REFS_DEPLOY_KEY` is a read-only deploy key for that private repository.
Store the private key PEM as the secret, and push tag `wotr-2.7.0` to that
repository, before the build jobs can pass. The checkout root is passed as
`-p:WrathInstallDir=...`. It has the same relative layout as a game install:
`Wrath_Data/Managed/Assembly-CSharp.dll`, every `Owlcat*.dll` and `Unity*.dll`
the project globs, `Wrath_Data/Managed/UnityModManager/UnityModManager.dll`,
`Wrath_Data/Managed/UnityModManager/0Harmony.dll`, and
`Mods/ModMenu/ModMenu.dll`. Filename case matters. The files are reference
assemblies, not the original game DLLs.

Nothing in either workflow uploads the workspace or that checkout as an
artifact or cache, and the build uses `--verbosity minimal`.

CI runs the build on `push` and on a pull request from this repository. A fork
pull request skips **Build the mod** because fork runs do not receive secrets.
The job fails the workflow when the build or the package check fails. The
offline tests still need the game runtime, so CI does not run them. A local
build with the game installed is unchanged: `GamePath.props` or
`-p:WrathInstallDir=` pointing at the install.

## Build the ZIP and attach it

After the version checks, the tag workflow runs:

```bash
dotnet build src/TurnBasedPartyAI/TurnBasedPartyAI.csproj -c Release \
  -p:WrathInstallDir="$GITHUB_WORKSPACE/wotr-reference-assemblies" \
  --verbosity minimal
```

`PackageMod` writes `artifacts/packages/TurnBasedPartyAI-X.Y.Z.zip`. Before the
draft is created, `scripts/prepare_nexus_release.py check-package` applies the
same ZIP rules as [the Nexus workflow](nexus-publishing.md): the archive
contains exactly `TurnBasedPartyAI/TurnBasedPartyAI.dll` and
`TurnBasedPartyAI/Info.json`, and `Info.json` `Version` matches the tag. The
new draft is created with that file attached. Review the title, the prerelease
flag, the notes and the ZIP, then publish the draft.
[Publish a release to Nexus Mods](nexus-publishing.md) downloads that published
asset and checks it again before asking for `nexus-publish` approval. Reject
that deployment to keep the release on GitHub only.

## A new game version

1. On a machine that has the new game install, write stripped reference
   assemblies for the DLLs listed above into `Acture/wotr-reference-assemblies`,
   with the same relative paths and filename case. If stripping a DLL fails,
   leave that file out. Do not commit the original.
2. Tag that commit `wotr-<game version>` (the current tag is `wotr-2.7.0`).
3. Change `ref:` in `.github/workflows/release-draft.yml` and
   `.github/workflows/ci.yml` to the new tag.
4. Build this mod with `-p:WrathInstallDir=` set to that tree before relying on
   the new tag.

## Preview the notes

Preview the draft text locally. This prints the title, the prerelease flag and
the notes, and does not call GitHub:

```powershell
python scripts/draft_release.py --tag vX.Y.Z --notes-file artifacts/release-notes.md
```

`python scripts/test_draft_release.py` checks the same rules. The published
0.0.1 release was written by hand and already exists, so a later run for that
tag leaves it alone.
