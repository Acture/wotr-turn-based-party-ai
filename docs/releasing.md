# Draft a GitHub release from a version tag

`.github/workflows/release-draft.yml` (**Draft release from version tag**) runs
when a tag `vX.Y.Z` is pushed. The tag is three numeric components with no
suffix. The workflow checks the tagged commit and the version sources, then
creates a **draft** GitHub Release. A person publishes that draft. Publishing
is what starts [the Nexus workflow](nexus-publishing.md), which still waits
for approval.

The workflow does not build the mod or attach a ZIP. It leaves a release that
already exists for the tag unchanged, including a draft you have edited.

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

## Build the ZIP locally and attach it

`dotnet build` compiles `TurnBasedPartyAI.csproj` against the game's
`Wrath_Data/Managed` assemblies (`Assembly-CSharp.dll` and the other game
libraries) and against Mod Menu (`ModMenu.dll`). Those files are not in this
repository. `EnsureWrathInstallDir` fails the build when the game path is
missing, and `EnsureModMenu` fails it when `ModMenu.dll` is missing. CI runs
only the Python checks for that reason: a GitHub-hosted runner cannot produce
`TurnBasedPartyAI-X.Y.Z.zip`. The draft is created with notes and no asset.

On a machine with the game and Mod Menu, check out the tagged commit and build:

```powershell
dotnet build src/TurnBasedPartyAI/TurnBasedPartyAI.csproj
```

The `PackageMod` target writes `artifacts/packages/TurnBasedPartyAI-X.Y.Z.zip`.
The ZIP contains `TurnBasedPartyAI/TurnBasedPartyAI.dll` and
`TurnBasedPartyAI/Info.json`. Upload that file to the draft:

```powershell
gh release upload vX.Y.Z artifacts/packages/TurnBasedPartyAI-X.Y.Z.zip
```

Review the title, the prerelease flag, the notes and the ZIP, then publish the
draft. [Publish a release to Nexus Mods](nexus-publishing.md) downloads that
published asset and checks it with `scripts/prepare_nexus_release.py` before
asking for `nexus-publish` approval. Reject that deployment to keep the release
on GitHub only.

Preview the draft text locally. This prints the title, the prerelease flag and
the notes, and does not call GitHub:

```powershell
python scripts/draft_release.py --tag vX.Y.Z --notes-file artifacts/release-notes.md
```

`python scripts/test_draft_release.py` checks the same rules. The published
0.0.1 release was written by hand and already exists, so a later run for that
tag leaves it alone.
