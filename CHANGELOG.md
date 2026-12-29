# Changelog

All notable changes, generated from [Conventional Commits](https://www.conventionalcommits.org/)
by [git-cliff](https://git-cliff.org). Regenerate with `make changelog`; do not edit by hand.

## [Unreleased]

### Bug fixes

- **core:** a paused step keeps its effects, so its cost is not lost ([`cbcd613`](https://github.com/sairambabu979-sys/multistep-agent/commit/cbcd613e8c4d4904121c14ecb39f6b933604cbc2))
- **runtime:** a pause or a cancel stops the work, and one process drives a run ([`454976f`](https://github.com/sairambabu979-sys/multistep-agent/commit/454976f0a0bf0a63c965a09469901633148c62ad))
- **llm:** an API that cannot be used pauses the run instead of failing it ([`d745def`](https://github.com/sairambabu979-sys/multistep-agent/commit/d745def8d9f4c165d30e68e382d6049aad38f6a5))
- resume evaluations safely and close replay gaps (#41) ([`2db1b16`](https://github.com/sairambabu979-sys/multistep-agent/commit/2db1b16989fd1f678430ca68ea8f92bed79aef32))

### Documentation

- how interrupted runs carry on (ADR-025) ([`ce0ba58`](https://github.com/sairambabu979-sys/multistep-agent/commit/ce0ba589b30f601c9eda3ab210cb6e5609d0c4df))
- the core now has 1,504 mutants, and all are caught ([`aa34a6b`](https://github.com/sairambabu979-sys/multistep-agent/commit/aa34a6b64b269ff239e141081fd63d48c31c3f95))

### Build and tooling

- bump the npm group in /web with 11 updates (#39) ([`c0157d5`](https://github.com/sairambabu979-sys/multistep-agent/commit/c0157d592eaf90159ac6c736d9cce39d340d7316))

## [0.2.3] - 2026-12-29

### Bug fixes

- **ci:** the nightly mutation run has the LICENSE its tests read ([`f14ba0e`](https://github.com/sairambabu979-sys/multistep-agent/commit/f14ba0e1439dd5c42a66562335b07b8587d4b0e4))

### Documentation

- install from PyPI, and say how to upgrade ([`c74691d`](https://github.com/sairambabu979-sys/multistep-agent/commit/c74691dfb34ee8772e69c7297a12da4e7e1c7efb))
- give the README full links, so they work on PyPI ([`0160b05`](https://github.com/sairambabu979-sys/multistep-agent/commit/0160b05bad3bf81ad96a60c822f8a7ca0b533d7d))
- record live-5, live-12 and live-13 ([`eed0bdb`](https://github.com/sairambabu979-sys/multistep-agent/commit/eed0bdb978dfb1c9394c1f6b429cd9799e305bd0))

### Tests

- **sandbox:** count open files through /dev/fd, which macOS has too ([`560de5e`](https://github.com/sairambabu979-sys/multistep-agent/commit/560de5e3b6ccb3166c356114d890d6f90d045094))

### Build and tooling

- **web:** vite 8.4.6, and check the build tools for known holes ([`1adfcd2`](https://github.com/sairambabu979-sys/multistep-agent/commit/1adfcd2e9222afa24de456a68b9dceb1159e3cc1))
- **release:** 0.2.3 ([`5635182`](https://github.com/sairambabu979-sys/multistep-agent/commit/5635182c1746d2589f34c467835cb1a9ca63cc6c))

## [0.2.2] - 2026-12-29

### Bug fixes

- the four problems the review of PR #23 found ([`efdfabd`](https://github.com/sairambabu979-sys/multistep-agent/commit/efdfabd028e1df9250e975a364c3f412d82b3bdf))
- **security:** check every line a change adds, whatever its file looks like ([`b24ad0c`](https://github.com/sairambabu979-sys/multistep-agent/commit/b24ad0ca971ff5c4602e96175f275612f367217e))
- **tools:** close a timed-out command's pipes, and number lines as git does ([`c14096d`](https://github.com/sairambabu979-sys/multistep-agent/commit/c14096d543e49e0a6ffb1ce96b3593fecc82041e))
- **service:** refuse bad input and damaged state files instead of failing ([`cecccac`](https://github.com/sairambabu979-sys/multistep-agent/commit/cecccace69d05d567d32229b949e27234b23bc76))
- **cli:** one line for bad input, never a traceback ([`6110ace`](https://github.com/sairambabu979-sys/multistep-agent/commit/6110ace25c39a927f34dd06e006f188fd2b06c1e))
- **tools:** stop a timed-out command on Python 3.12, whatever it prints ([`2bceb01`](https://github.com/sairambabu979-sys/multistep-agent/commit/2bceb01f8198d6da8fba6aff4c86019d5fc4eec3))

### Documentation

- **changelog:** regenerate ([`31c9a64`](https://github.com/sairambabu979-sys/multistep-agent/commit/31c9a641f23dd5a0bbddde82cb69d14b96c8fcf7))
- **changelog:** regenerate ([`c771893`](https://github.com/sairambabu979-sys/multistep-agent/commit/c7718930631a91240a7fded4d88154c5fbdeec5f))

### Build and tooling

- **release:** 0.2.1 ([`d8ef153`](https://github.com/sairambabu979-sys/multistep-agent/commit/d8ef153966e4f7cba482739dcf6ad0e39fc868f8))
- **release:** 0.2.2 ([`76fa572`](https://github.com/sairambabu979-sys/multistep-agent/commit/76fa57212a714ef911a6a5d8bf0ae98a0730b369))

## [0.2.0] - 2026-12-14

### Features

- **cli:** name the approver with MSA_BY, and say so when no login name exists ([`915ec2c`](https://github.com/sairambabu979-sys/multistep-agent/commit/915ec2c2d57382d5d4322a269b6ef166ac518cb5))
- **cli:** msa config init writes a starter msa.toml, fitted to a repository with --repo ([`fa19c8b`](https://github.com/sairambabu979-sys/multistep-agent/commit/fa19c8b13c90f6eaf9a7492c21473e276b7c2b24))
- **eval:** arm CC, Claude Code alone on the same tasks ([`6c781a7`](https://github.com/sairambabu979-sys/multistep-agent/commit/6c781a78d2446c7795a666a06c50c01a2d7b773d))

### Bug fixes

- **sandbox:** let containers run scripts from /tmp and give them a login name ([`604a4b9`](https://github.com/sairambabu979-sys/multistep-agent/commit/604a4b91d8d11c702c29959317e6835d6feb99e6))
- **worktree:** give the run base commit a conventional subject ([`78ba5c4`](https://github.com/sairambabu979-sys/multistep-agent/commit/78ba5c4a2066869632eb5e758906fc8058c5f6b4))
- **cli:** align simulate's header with its rows ([`e7ad1cc`](https://github.com/sairambabu979-sys/multistep-agent/commit/e7ad1cc74608a94030756d8b1043b723a44ab4e2))
- **cli:** stop before a run without credentials, and unwrap help paragraphs ([`a3d32ac`](https://github.com/sairambabu979-sys/multistep-agent/commit/a3d32acb0d53271c79def0884fda835cd887772d))
- **cli:** preflight credentials before journaling and unwrap group help ([`b2f6bcd`](https://github.com/sairambabu979-sys/multistep-agent/commit/b2f6bcd904a05cc6748803f9d8a4089ba5595bd9))
- **cli:** stop msa eval run before its first run when there are no credentials ([`a330218`](https://github.com/sairambabu979-sys/multistep-agent/commit/a330218ad6d612cba911af616f4d1f6a0b607720))

### Documentation

- name the approver with MSA_BY ([`bd0f9b8`](https://github.com/sairambabu979-sys/multistep-agent/commit/bd0f9b8e65c117f45175b919559a8a84aa4b302f))
- **changelog:** regenerate ([`f45a677`](https://github.com/sairambabu979-sys/multistep-agent/commit/f45a677f79408d7191234a90f7d6452d87ae421c))
- **readme:** install with uv tool, and what a repository needs ([`1627fa6`](https://github.com/sairambabu979-sys/multistep-agent/commit/1627fa672a149523d0b95afa33e1ec82a50db21b))
- **demo:** an animated picture of the definition-of-done run ([`e86bbc7`](https://github.com/sairambabu979-sys/multistep-agent/commit/e86bbc7fc3975d36edebdfa2013164fe7cba805d))
- **readme:** a one-screen showcase, with the reference moved to docs ([`4f1d2fe`](https://github.com/sairambabu979-sys/multistep-agent/commit/4f1d2fe9dae4e99589c40ee1b872a130b6a4dd5f))
- **changelog:** regenerate ([`49f15a7`](https://github.com/sairambabu979-sys/multistep-agent/commit/49f15a7b4e4ffcdc5b03fe20744f0b0e130a553c))

### Tests

- one helper for an environment without credentials ([`7c3b0fb`](https://github.com/sairambabu979-sys/multistep-agent/commit/7c3b0fbf3de652fdcd8f9e2b16c03021ed7c5e03))

### Build and tooling

- build the wheel, install it and use it outside the repository ([`fd60146`](https://github.com/sairambabu979-sys/multistep-agent/commit/fd60146001fe48efe478497bad829cc976b3fb4f))
- **release:** publish to PyPI from a version tag, with trusted publishing ([`c8dcd14`](https://github.com/sairambabu979-sys/multistep-agent/commit/c8dcd14a5b172708d853206750bf1d336ac1dfee))
- project URLs, keywords and classifiers for the PyPI page ([`7770a18`](https://github.com/sairambabu979-sys/multistep-agent/commit/7770a18c28721b31fa59c5a4ed024514937c4b3f))
- bump the actions group across 1 directory with 2 updates ([`3734de9`](https://github.com/sairambabu979-sys/multistep-agent/commit/3734de995ab0cfe25988744d86b312a295b2cfb4))
- **release:** 0.2.0 ([`e7c6b6c`](https://github.com/sairambabu979-sys/multistep-agent/commit/e7c6b6c5c6edc0db50a6253c7cbcc6a1d508a9ab))

## [0.1.1] - 2026-12-06

### Bug fixes

- **cli:** print the bracketed help text Rich markup was dropping ([`2968bb9`](https://github.com/sairambabu979-sys/multistep-agent/commit/2968bb940b9270c6cd617ee53949d1cf3db66c16))

### Documentation

- **changelog:** regenerate ([`aac3659`](https://github.com/sairambabu979-sys/multistep-agent/commit/aac3659f57150828e7a370c3604a24dfc91abca9))

### Build and tooling

- bump the actions group with 5 updates ([`252a43d`](https://github.com/sairambabu979-sys/multistep-agent/commit/252a43dbb10d30d2f7b5ce7de10f193f3c438fbc))
- **release:** 0.1.1 ([`691a30e`](https://github.com/sairambabu979-sys/multistep-agent/commit/691a30e220248a05a1763b066fbbaae727bcbeb2))

## [0.1.0] - 2026-12-04

### Features

- **core:** M1 pure, event-sourced orchestrator state machine ([`ba94af4`](https://github.com/sairambabu979-sys/multistep-agent/commit/ba94af413dceed1c0a47b811031ce073587f4204))
- **core:** EffectFailed escape and fold() for resuming from snapshots ([`35aab3c`](https://github.com/sairambabu979-sys/multistep-agent/commit/35aab3cbad71669016f356aaa5ad8b4fb8ff7192))
- **runtime:** M2 journal, interpreter, simulator, and crash-recovery tests ([`51ecdc9`](https://github.com/sairambabu979-sys/multistep-agent/commit/51ecdc9f7fe50191e8f2cf65c8788b77995d6714))
- **config:** msa.toml holds every model id, effort, beta, price and limit ([`8058e8e`](https://github.com/sairambabu979-sys/multistep-agent/commit/8058e8e39feea063d365f88935f8b603f3490e61))
- **llm:** budgeted, replayable Messages API gateway (M3) ([`bc0b898`](https://github.com/sairambabu979-sys/multistep-agent/commit/bc0b8984ffabc85699dd815731bae2821bbd4b98))
- **cli:** msa llm ping, a recordable two-turn health check ([`59000fc`](https://github.com/sairambabu979-sys/multistep-agent/commit/59000fcbba20071b760f17c06468419c3d12b344))
- **tools:** race-free path confinement, capabilities and the local sandbox (M4) ([`1d5e4d3`](https://github.com/sairambabu979-sys/multistep-agent/commit/1d5e4d35b87e72a1867be6597e77be4d11fdc2ba))
- **prefs:** the preferences skill: layered, scoped, conflict-checked (M5) ([`5a07425`](https://github.com/sairambabu979-sys/multistep-agent/commit/5a07425f7966ecb926a7a1cdf3a71a67a0cfdb01))
- **runtime:** real INTAKE, preference checks, and msa prefs (I-16) ([`1627deb`](https://github.com/sairambabu979-sys/multistep-agent/commit/1627deb3e29c3449146426493f508d10f56894e5))
- **agents:** the Planner and Coder: schemas, prompts and invocations (M6) ([`bee5d0e`](https://github.com/sairambabu979-sys/multistep-agent/commit/bee5d0e662a2e752a664ea15bc0014ee2df6c6d1))
- **runtime:** live runs with the Planner, Coder and VERIFYING; msa run (M6) ([`94b39c8`](https://github.com/sairambabu979-sys/multistep-agent/commit/94b39c8f106de8bae91f6800eeeb632391300950))
- **runtime:** the Tester: blind acceptance tests, fail-before/pass-after, flakes, triage (M7) ([`f2687d2`](https://github.com/sairambabu979-sys/multistep-agent/commit/f2687d2d62be39e974f76c06cb43a1f503cfcc41))
- **core:** objective arbitration before a human, and no clock while one is asked ([`cc15a59`](https://github.com/sairambabu979-sys/multistep-agent/commit/cc15a5983d25ae2479a5c63fe26f080f44a3d04c))
- **agents:** the Reviewer and the Arbiter, author moves and repro tests (M8) ([`743362b`](https://github.com/sairambabu979-sys/multistep-agent/commit/743362bd9a67d01a534a9c2da414fe38aebda5c1))
- **runtime:** review, negotiation and the arbitration ladder; msa approve and msa rule (M8) ([`519186b`](https://github.com/sairambabu979-sys/multistep-agent/commit/519186b6ddeba6fce1d12700383cf91279bc7a11))
- **core:** rebuild the state machine on the twenty AEGIS phases ([`dd35f40`](https://github.com/sairambabu979-sys/multistep-agent/commit/dd35f402bcbdb58ff23681fd3e0ca238d59da6ab))
- **runtime:** executors for admission, context, integration, security, release ([`ed140ca`](https://github.com/sairambabu979-sys/multistep-agent/commit/ed140caf368cf7336924de438afa1df4383bef2c))
- **skills:** a versioned skills registry and a security policy above preferences ([`83afb29`](https://github.com/sairambabu979-sys/multistep-agent/commit/83afb2911302c1f249d816f40dd6383f2573d09a))
- **service:** an HTTP API with roles, a live event stream, an audit log and traces ([`0223721`](https://github.com/sairambabu979-sys/multistep-agent/commit/0223721ffa9d4ff656bdd8871c6c7201c301829e))
- **web:** the AEGIS workbench over the HTTP API ([`3a797c6`](https://github.com/sairambabu979-sys/multistep-agent/commit/3a797c6b3a2a94d470fa50b37048d1052cdc64a9))
- **tools:** agent commands run without network where the kernel allows ([`9686066`](https://github.com/sairambabu979-sys/multistep-agent/commit/9686066cc21122faa9f4ea85e669081515bbe850))
- **release:** PR titles in the task's own words, and what the gates caught ([`ac53646`](https://github.com/sairambabu979-sys/multistep-agent/commit/ac53646a4fbd487f3b66163666efdf130bf4e058))
- **runtime:** a PostgreSQL journal beside SQLite ([`d32a98b`](https://github.com/sairambabu979-sys/multistep-agent/commit/d32a98b9a178dd578d8258c7103104c787bcf960))
- **runtime:** drive runs with Temporal ([`652eb68`](https://github.com/sairambabu979-sys/multistep-agent/commit/652eb6806181615a2da55dabad79570c5f1f8814))
- **service:** run, answer and serve runs on Temporal ([`a8ad14e`](https://github.com/sairambabu979-sys/multistep-agent/commit/a8ad14e52b4342773452e4dc6eefc4d528cf6eee))
- **evals:** a 20-task corpus with hidden tests, and a check that every task is fair ([`7d106ac`](https://github.com/sairambabu979-sys/multistep-agent/commit/7d106ac5031919916208a820e7b98703040179d9))
- **evals:** run the corpus through arms B and D and score by hidden tests ([`2202092`](https://github.com/sairambabu979-sys/multistep-agent/commit/220209259e65319922bf6368f999631582c2b193))
- **evals:** the report, a pre-registered decision rule, msa eval, and a manual workflow ([`f79cb3a`](https://github.com/sairambabu979-sys/multistep-agent/commit/f79cb3af40d384b2e5f4f8bbe81b88d93492b4d6))
- **evals:** the decision rule also requires the paired test, over three repeats ([`cbacf5b`](https://github.com/sairambabu979-sys/multistep-agent/commit/cbacf5b554ecfdf0f8e743c913a2a438012961fa))
- **evals:** try a run that errors once more, and keep what it spent ([`42c95d7`](https://github.com/sairambabu979-sys/multistep-agent/commit/42c95d73a1f36ea6c588e0dbb85d527aa6934d94))
- **release:** the PR names the risks the plan named, for the person who approves ([`9b25891`](https://github.com/sairambabu979-sys/multistep-agent/commit/9b258912d8e1c2ea7f9856abb7e338ee5257110b))
- **release:** push an approved release and open its pull request, if asked (M10) ([`b5da208`](https://github.com/sairambabu979-sys/multistep-agent/commit/b5da2089efc881833116aeb9d9154280ac223929))
- **sandbox:** an optional container backend for repositories you do not trust ([`099311f`](https://github.com/sairambabu979-sys/multistep-agent/commit/099311ff12bc124d480f70659709308539ff3125))
- **security:** audit the pinned Python dependencies a change adds, by default ([`8f08abd`](https://github.com/sairambabu979-sys/multistep-agent/commit/8f08abd03070dd44a185a9b08733978b11afd7e3))
- **llm:** a one-hour prompt cache, configurable, priced at its own rate ([`08407ca`](https://github.com/sairambabu979-sys/multistep-agent/commit/08407ca9b46a12d2f0709f92b4a6e7db6380f8e2))
- **llm:** bound what tool results add to the transcript ([`f2600bc`](https://github.com/sairambabu979-sys/multistep-agent/commit/f2600bce717ff70040aa5310e62e9c8870a3ad87))
- **runtime:** per-role effort for one run, journaled and in the metrics ([`b9a0c83`](https://github.com/sairambabu979-sys/multistep-agent/commit/b9a0c83249092f85ee75e2ffe09851c8c4729872))
- msa publish retries a failed push, git works in the container sandbox, cli split by group ([`d74672f`](https://github.com/sairambabu979-sys/multistep-agent/commit/d74672fe8423a36c9b69f7f2c1105508314114eb))
- **llm:** mask secrets in prompts and tool results before they are sent ([`bdd1553`](https://github.com/sairambabu979-sys/multistep-agent/commit/bdd1553057fb356f84f051888048509f1b14ff33))

### Bug fixes

- **llm:** strict-mode schema transform and tool-result replay ([`33a285b`](https://github.com/sairambabu979-sys/multistep-agent/commit/33a285bf839d736ca6202fe9c446e4a06c340898))
- **tools:** refuse a path that changes while it is being resolved ([`92f567c`](https://github.com/sairambabu979-sys/multistep-agent/commit/92f567cf95998448f89a71101e029851aef988e0))
- **prefs:** attribute Ruff prefix selector diagnostics ([`9e71089`](https://github.com/sairambabu979-sys/multistep-agent/commit/9e710891bec76be8b453bf6c406eddcffd4330b4))
- **prefs:** ignore Ruff diagnostics without rule codes ([`89a99ef`](https://github.com/sairambabu979-sys/multistep-agent/commit/89a99ef8be3b726e6dc531d91833e25751c1924f))
- **tests:** allow macOS-added sandbox environment setting ([`484e914`](https://github.com/sairambabu979-sys/multistep-agent/commit/484e914459e6a9af311e684a154714798329e92b))
- **tools:** protect worktree control paths themselves ([`53f4b34`](https://github.com/sairambabu979-sys/multistep-agent/commit/53f4b3447ba917ae29a70209895efc48a709bf52))
- **prefs:** validate regexes with ripgrep at load time ([`0510473`](https://github.com/sairambabu979-sys/multistep-agent/commit/0510473644aac45d156bc4cc4a3c09e967166e05))
- **prefs:** reject incomplete or malformed check reports ([`e0579e0`](https://github.com/sairambabu979-sys/multistep-agent/commit/e0579e091574b6d51066e3f6bb765e66062eec9e))
- **prefs:** treat a silent rg --files exit 1 as no files ([`1e765af`](https://github.com/sairambabu979-sys/multistep-agent/commit/1e765afc9466b548b44fccb1494605f08f6d8574))
- **tools:** protect the .git file of linked worktrees and submodules ([`ff01412`](https://github.com/sairambabu979-sys/multistep-agent/commit/ff014128d4a21fb3cc9c4721f92ea407b875e61a))
- **runtime:** keep pytest from collecting TesterExecutor as a test class ([`d71bfc4`](https://github.com/sairambabu979-sys/multistep-agent/commit/d71bfc48544d9a2af046532a5d029a7fdc03650e))
- **runtime:** only acceptance tests that ran count, on the delivered tree (ADR-013) ([`d956d7c`](https://github.com/sairambabu979-sys/multistep-agent/commit/d956d7c1e7123b75ac4bd15e0ecbbebee0688c68))
- **core:** a run waiting on a person never expires while it waits ([`a100d68`](https://github.com/sairambabu979-sys/multistep-agent/commit/a100d68c98f9e7c0a31ed7bf47eb0adc49ab9960))
- **live-run:** say what the crash actually killed, and record live-2 ([`1f689de`](https://github.com/sairambabu979-sys/multistep-agent/commit/1f689de757538b03b1a6b56bb2c8d88e45658e15))
- **test:** a process reaped mid-read is gone, not an error ([`7771138`](https://github.com/sairambabu979-sys/multistep-agent/commit/7771138b6649ef287f03b546e31b498309a83176))
- **live-run:** a release nobody approved reports nothing, and record live-3 ([`b30478e`](https://github.com/sairambabu979-sys/multistep-agent/commit/b30478eb9d7277dd9565a9208a32aaa24fdddb93))
- **live-run:** log every effect start, and count only a real kill as a crash ([`2fe9e73`](https://github.com/sairambabu979-sys/multistep-agent/commit/2fe9e73a3e43f73df5904181686b40b4d22eb4b5))
- **runtime:** a record after a torn line starts its own line ([`7e23252`](https://github.com/sairambabu979-sys/multistep-agent/commit/7e232524e55e2cd061f76134cb986e86b345d4c3))
- **live-run:** a release waiting for its reviewer no longer holds up the next run ([`add71eb`](https://github.com/sairambabu979-sys/multistep-agent/commit/add71ebb74b1a72440a19cc71d70db9e7b044a9f))
- **live-run:** the spending job's queue gets a name no old run holds ([`0634ea9`](https://github.com/sairambabu979-sys/multistep-agent/commit/0634ea97f7cf2ac786512efdfca219afd6092b7e))
- **release:** the PR says what settled each finding, never a negotiation it didn't have ([`bb48408`](https://github.com/sairambabu979-sys/multistep-agent/commit/bb48408df52802bfae62595eef251aba3689ef9d))
- **ci:** mutmut copies the workflow files the live-run workflow tests read ([`ed3de30`](https://github.com/sairambabu979-sys/multistep-agent/commit/ed3de303d779bbf561c4798de135e8b70c2b179b))
- **release:** a revised run's PR says its summary is the plan's, and lists each revision ([`8c2d470`](https://github.com/sairambabu979-sys/multistep-agent/commit/8c2d4700b3de2c45593ac719b6672462478b1336))
- **test:** the parked-run Temporal test waits for the park it asserts on ([`f2fd34d`](https://github.com/sairambabu979-sys/multistep-agent/commit/f2fd34dedfccbe6e2e25dac2c9e747bc2049c675))
- **ci:** mutmut copies evals/ whole, so the nightly mutation run starts ([`6a7cd58`](https://github.com/sairambabu979-sys/multistep-agent/commit/6a7cd580e0f87cc7ef4d11a3600dd78127356c81))
- **sandbox:** a preference's ripgrep check runs on this machine ([`743d73f`](https://github.com/sairambabu979-sys/multistep-agent/commit/743d73f7ea1dbf45345cb6082354fbdb56566f9f))
- **sandbox:** only ripgrep may skip the container ([`6267165`](https://github.com/sairambabu979-sys/multistep-agent/commit/6267165aa026a81ce16db18e8e944579f8d7ea70))
- **sandbox:** a regex check confines its paths again before ripgrep runs here ([`b9cd7d1`](https://github.com/sairambabu979-sys/multistep-agent/commit/b9cd7d1cf38c17d082c1a7c2a81366762b5dc08b))
- **ci:** the quickstart check runs against a journal of its own ([`90ad671`](https://github.com/sairambabu979-sys/multistep-agent/commit/90ad6714f8e52afb64d86e60358fc5b2ff43bb92))
- **cli:** refuse `inspect --at` past the run's last event ([`a1473bf`](https://github.com/sairambabu979-sys/multistep-agent/commit/a1473bf998cea4a9efe739acd0c6e3d42e80d93b))
- **journal:** `load(upto=...)` past the head raises instead of clamping ([`cb237c7`](https://github.com/sairambabu979-sys/multistep-agent/commit/cb237c7981763c661cfb18aaa7f4b64586111aef))
- **journal:** PastTheEnd survives a pickle round trip ([`4f0cd72`](https://github.com/sairambabu979-sys/multistep-agent/commit/4f0cd720657799b74cdead50d786308ed3f4ee95))
- **sandbox:** keep container code from rewriting a worktree's .git file ([`ae2c2d6`](https://github.com/sairambabu979-sys/multistep-agent/commit/ae2c2d6cad40e7eb54d1bf4234ae57a732d0dd5b))
- **journal:** keep the runs schema droppable on SQLite 3.50 ([`7157a23`](https://github.com/sairambabu979-sys/multistep-agent/commit/7157a2357209cad4321e785fa4380daa925d7a73))
- **llm:** mask tool results recorded before masking when they are replayed ([`32a12eb`](https://github.com/sairambabu979-sys/multistep-agent/commit/32a12ebd5710065f905e86d8181366a36fae55c5))

### Performance

- **runtime:** run the static checks at once, bounded, in a fixed order ([`4810dcd`](https://github.com/sairambabu979-sys/multistep-agent/commit/4810dcd367d440554a4dee087feed7214ca30e8c))
- **service:** metrics from journal rollups, and a run page driven by its stream ([`c329f85`](https://github.com/sairambabu979-sys/multistep-agent/commit/c329f852e4f53a922b0170c159c919b204879359))
- **runtime:** UNIT_TESTING fails faster: no base run once head fails, no reruns for errors ([`c969e61`](https://github.com/sairambabu979-sys/multistep-agent/commit/c969e61cebc8976c7415ef7e0e3711d18e1c1b58))

### Refactoring

- **globs:** one glob language below every layer that matches paths ([`5b9092b`](https://github.com/sairambabu979-sys/multistep-agent/commit/5b9092b00f01a1859cea6d83b5f5fdaaa0726d94))

### Documentation

- add engineering plan for the multistep agent ([`0e00677`](https://github.com/sairambabu979-sys/multistep-agent/commit/0e00677373f5c02be206b4249b67a052ec7dc217))
- record mutation testing, msa.toml and the changelog in PLAN and README ([`68c51fe`](https://github.com/sairambabu979-sys/multistep-agent/commit/68c51fe2ff772bd14fffd37eca40fe39b785ca41))
- ADR-008 for the gateway, and M3 status in PLAN and README ([`1b5408d`](https://github.com/sairambabu979-sys/multistep-agent/commit/1b5408d91542575f4a1b78159c4cfbc97cd307fa))
- **changelog:** regenerate for M3 ([`cb9386a`](https://github.com/sairambabu979-sys/multistep-agent/commit/cb9386a889d7f2b0e2210df45cff6a18edeec14e))
- ADR-009 for the tool layer, and M4 status in PLAN and README ([`5b57976`](https://github.com/sairambabu979-sys/multistep-agent/commit/5b579762e70aabe929ecccc4555b143b9abca9d5))
- **changelog:** regenerate for M4 ([`7f3d3fe`](https://github.com/sairambabu979-sys/multistep-agent/commit/7f3d3fe84e60d02d0041f78fef839bf664b643d0))
- ADR-010 for preferences, and M5 status in PLAN and README ([`557ed9b`](https://github.com/sairambabu979-sys/multistep-agent/commit/557ed9b6db49165d7b9814226b2af00e3d4c0e68))
- **changelog:** regenerate for M5 ([`8acb6a5`](https://github.com/sairambabu979-sys/multistep-agent/commit/8acb6a54033bd695b449ef61d2e75d0578542a3d))
- ADR-011 for the first slice, and M6 status in PLAN and README ([`5dc6b89`](https://github.com/sairambabu979-sys/multistep-agent/commit/5dc6b892bdfd09cc627996dd8f004055628c9fa3))
- **changelog:** regenerate for M6 ([`612eef3`](https://github.com/sairambabu979-sys/multistep-agent/commit/612eef3740d30804f5602422b6547f2b735cdc60))
- mark I-01, I-02 and I-14 green in PLAN (CI run 42386339304) ([`a45f4ff`](https://github.com/sairambabu979-sys/multistep-agent/commit/a45f4ff652981f4cd7f90fd6c5e9391fbd023604))
- ADR-012 for the Tester, and M7 status in PLAN and README ([`f0c9039`](https://github.com/sairambabu979-sys/multistep-agent/commit/f0c90392b9b77c41c15973137f8057ba5a7b8af5))
- **changelog:** regenerate for M7 ([`d4d25c5`](https://github.com/sairambabu979-sys/multistep-agent/commit/d4d25c5441ffa825dda4f9e4ce5ced281f0fed08))
- ADR-013 for evidence integrity, and I-17 in PLAN and README ([`3a06c34`](https://github.com/sairambabu979-sys/multistep-agent/commit/3a06c34749a65727bb1cba810e3cb14a7d6de822))
- **changelog:** regenerate for the t3 merge and ADR-013 ([`6aa70f8`](https://github.com/sairambabu979-sys/multistep-agent/commit/6aa70f82e4f29cda3f5d21947764b5182ae191dd))
- ADR-014 for review and negotiation, and M8 status in PLAN and README ([`e066fd9`](https://github.com/sairambabu979-sys/multistep-agent/commit/e066fd95b630d0f9b38c1902960e1bfb7796480b))
- **changelog:** regenerate for M8 ([`60925bc`](https://github.com/sairambabu979-sys/multistep-agent/commit/60925bc8359f506b1fba9e3062d2089776491450))
- the AEGIS workflow in the README, ADR-015 verification, PLAN name map ([`e63c227`](https://github.com/sairambabu979-sys/multistep-agent/commit/e63c2275236e85eb513a33fb189a826050c2b9e5))
- **changelog:** regenerate for the AEGIS core and stages ([`09597de`](https://github.com/sairambabu979-sys/multistep-agent/commit/09597def4cf460774de033b1c624b0115a52d9ab))
- **adr:** ADR-017, PostgreSQL storage and Temporal orchestration ([`d4841ec`](https://github.com/sairambabu979-sys/multistep-agent/commit/d4841ec083c4ab922ef5a098eecaceb077e24091))
- live-3 released by a person and completed ([`f868d3c`](https://github.com/sairambabu979-sys/multistep-agent/commit/f868d3cb6d36e51283b6797ce232c71cbb97140d))
- live-4, the first crash checked against every effect start ([`af6d7c8`](https://github.com/sairambabu979-sys/multistep-agent/commit/af6d7c8b5152fc0fe57376f98206404af26f3694))
- live-7, a planted defect caught and fixed by the real roles ([`743acc2`](https://github.com/sairambabu979-sys/multistep-agent/commit/743acc21a2c5c1aa5d653338d7b3606e67cef812))
- live-8, the scale defect caught by tests too, and why review never negotiates ([`c9d0532`](https://github.com/sairambabu979-sys/multistep-agent/commit/c9d05320609ea6d609e194771e9913dc5669df53))
- **live-run:** the scale seed's docstring says what live-8 showed ([`7a8bd19`](https://github.com/sairambabu979-sys/multistep-agent/commit/7a8bd19053d3ea54d0ab7f953f27c3c0323a2f64))
- live-9, the first negotiation with the real model ([`23e8ba1`](https://github.com/sairambabu979-sys/multistep-agent/commit/23e8ba1b5406e2072f26f09fb1397deeb56c0aaa))
- live-10, the repro test and the Arbiter with the real model ([`eed7ad3`](https://github.com/sairambabu979-sys/multistep-agent/commit/eed7ad3a5743ae05821e79cf9ed7b908e3ae10c6))
- live-11, a true finding upheld by the repro test and fixed ([`ae9112e`](https://github.com/sairambabu979-sys/multistep-agent/commit/ae9112e4ce1581ed496dd8b673aed4641fe33105))
- live-11's release was approved by a person and published ([`5e76378`](https://github.com/sairambabu979-sys/multistep-agent/commit/5e76378ab64aad4884b5048bbfd8e814e3207fc4))
- **changelog:** regenerate for the live runs, the eval and the release risks ([`a4ccd03`](https://github.com/sairambabu979-sys/multistep-agent/commit/a4ccd034cf52f8f95a6401ae9f91482db37358b8))
- PLAN, README and CHANGELOG say what is actually done ([`8fe6b35`](https://github.com/sairambabu979-sys/multistep-agent/commit/8fe6b35bde0ba7f46356e9f95d7722a1ab536860))
- **security:** the M10 security checklist, and the README quickstart checked in CI ([`1515504`](https://github.com/sairambabu979-sys/multistep-agent/commit/1515504599723f8b1252696c77a6e38ce53d8f45))
- **changelog:** regenerate ([`7a66566`](https://github.com/sairambabu979-sys/multistep-agent/commit/7a66566488576d73b9f5957e3b43b9525e05fe9a))
- **changelog:** regenerate ([`07c7424`](https://github.com/sairambabu979-sys/multistep-agent/commit/07c7424e391051b3713ba477c6398d004dd0b707))
- **changelog:** regenerate ([`2a72256`](https://github.com/sairambabu979-sys/multistep-agent/commit/2a72256e3d47f89a512a382a268cf23689c12b0e))
- README for the one-hour cache, bounded tool results and faster gates; regenerate the changelog ([`2888546`](https://github.com/sairambabu979-sys/multistep-agent/commit/2888546c0ba2f1fdc57dc62e93af182050d9e687))
- close the security gaps and M3, drop eval arms A and C, scope production to the CLI ([`335467a`](https://github.com/sairambabu979-sys/multistep-agent/commit/335467a4fe006a92589b8767e0e911cc7e1bcd2d))
- **changelog:** regenerate ([`65fbc72`](https://github.com/sairambabu979-sys/multistep-agent/commit/65fbc72870bc5f7a9dc710a764d05d41f3608a6a))
- **changelog:** regenerate ([`53d0229`](https://github.com/sairambabu979-sys/multistep-agent/commit/53d0229f82be9697e591c9999b91af60d2857908))
- **changelog:** regenerate ([`56c0e72`](https://github.com/sairambabu979-sys/multistep-agent/commit/56c0e72e4a3175730a95c1b4936c4ecdca6f1b4e))

### Tests

- **core:** mutation testing kills all 1,070 core mutants ([`22c4800`](https://github.com/sairambabu979-sys/multistep-agent/commit/22c4800f21b50b8bb3dd0a05e5957bda9d59e6aa))
- **cli:** make the budget-override test deterministic ([`eb4f6b9`](https://github.com/sairambabu979-sys/multistep-agent/commit/eb4f6b94a7ac98de26bb9bb5514bb060413e7d8b))
- **tools:** expect the requested file in permission errors ([`e16e5db`](https://github.com/sairambabu979-sys/multistep-agent/commit/e16e5dbeb26663dd42f6fb43e4ecfd2a2041b61a))
- **chaos:** race the symlink swap from its own process, not a thread ([`f57ac8c`](https://github.com/sairambabu979-sys/multistep-agent/commit/f57ac8c5391ded662b6486aa77d757c18c23ce79))
- AEGIS stages on real worktrees and the human gates on the CLI ([`34542d5`](https://github.com/sairambabu979-sys/multistep-agent/commit/34542d5e8a2331ef5a930dd95006a62be49d2e46))
- **demo:** the definition-of-done run, with seeded bugs and a real crash ([`cf67102`](https://github.com/sairambabu979-sys/multistep-agent/commit/cf67102182e96e1f0d8a5407ae2629649df4fb41))
- **temporal:** worker loss on the real dev server ([`cb4e35e`](https://github.com/sairambabu979-sys/multistep-agent/commit/cb4e35eb77509ca89bb3a4071dddc2a9f2290bd6))
- **control:** the Deferred ledger validates and holds, never journals ([`ad02b40`](https://github.com/sairambabu979-sys/multistep-agent/commit/ad02b4005b920ab45fd46cfc5825b4724088d61c))
- SIGKILL a run while its sandboxed pytest runs, then resume it ([`730b4ea`](https://github.com/sairambabu979-sys/multistep-agent/commit/730b4eac5e7eba2f488fd4d65d8f711dbc504af0))
- **evals:** read the eval CLI's usage error without its colour codes ([`2448ad6`](https://github.com/sairambabu979-sys/multistep-agent/commit/2448ad6e1bc21d45027f051d00f9b03853fcb581))
- **sandbox:** the definition-of-done run through every gate in containers ([`0737db9`](https://github.com/sairambabu979-sys/multistep-agent/commit/0737db9728ce17a6f1aa9fd09e483c3b8256bcf2))
- **sandbox:** the container demo shows nothing else ran on this machine ([`d0e7741`](https://github.com/sairambabu979-sys/multistep-agent/commit/d0e77410e4dc566d53132e900c04fc40172d5d64))
- **agents:** the never-instructions sentence must be one sentence ([`8df0d74`](https://github.com/sairambabu979-sys/multistep-agent/commit/8df0d74454c24b1510263b6817b5b712c6c8b40a))
- **sandbox:** the demo image installs uv.lock's versions and hashes on a pinned base ([`20459a7`](https://github.com/sairambabu979-sys/multistep-agent/commit/20459a748e5437eb06c20834856cd9560a9a5016))
- **ci:** the quickstart job gets nothing a pull request's tests do not ([`480782a`](https://github.com/sairambabu979-sys/multistep-agent/commit/480782a8901c623ae9b5262c8e99c397ee2cf022))
- **llm:** record the live ping cassette ([`cc28bd4`](https://github.com/sairambabu979-sys/multistep-agent/commit/cc28bd453263d8dfdc8ceda6f8112bba56e44719))
- **web:** match the timeline's event, not its screen-reader announcement ([`04e5cc9`](https://github.com/sairambabu979-sys/multistep-agent/commit/04e5cc983670a825da7ebd942ce4f375fbd0b316))

### Build and tooling

- M0 project skeleton, tooling, CI, and ADRs ([`94d1923`](https://github.com/sairambabu979-sys/multistep-agent/commit/94d19235d6d6d91120ce3aad105a60881cb16ab4))
- conventional-commit subject check ([`3d83448`](https://github.com/sairambabu979-sys/multistep-agent/commit/3d834486043f2cbf895d9470a46b81ed1021d9ac))
- wire mutation testing, changelog, config and commit checks ([`3480a03`](https://github.com/sairambabu979-sys/multistep-agent/commit/3480a03907883887a904de489dc1da8c2f089753))
- generate CHANGELOG.md, keeping subjects as written ([`72f8a37`](https://github.com/sairambabu979-sys/multistep-agent/commit/72f8a370c1869229cdfe13054010e6194b5d61fa))
- audit the locked Python dependencies for known vulnerabilities ([`70da8bb`](https://github.com/sairambabu979-sys/multistep-agent/commit/70da8bba4c98d3f299c36549f6e951d6828cfa32))
- a manual live run of the agents, stopped at the human gate ([`4b6b249`](https://github.com/sairambabu979-sys/multistep-agent/commit/4b6b249950df9b3327653a42123b3ae248b4d232))
- require network isolation, and crash the live run to resume it ([`6aea6ae`](https://github.com/sairambabu979-sys/multistep-agent/commit/6aea6ae284d4c4ff82c8515f6261dbe19ce05e17))
- **live-run:** a release job behind a person's approval, and a round-trip task ([`9a96834`](https://github.com/sairambabu979-sys/multistep-agent/commit/9a9683407f504017cfae509e0a79014ca55bafae))
- **live-run:** a thread-safety task, where review has room to find something ([`2122b0e`](https://github.com/sairambabu979-sys/multistep-agent/commit/2122b0e9785dfdd193ac5ea1d6c53dec8476ee8b))
- **live-run:** a seeded run, one planted bug for the real roles to find ([`e5afb00`](https://github.com/sairambabu979-sys/multistep-agent/commit/e5afb0084b629b6258b363931e5ff46b32bfce20))
- **live-run:** a restock-atomic task, so the seeded bug breaks a stated rule ([`a7b601a`](https://github.com/sairambabu979-sys/multistep-agent/commit/a7b601a587b806274d27b5ef7ccb1bbf4baad437))
- **live-run:** a scale seed that only a reviewer holding the code to the task can catch ([`7af9d97`](https://github.com/sairambabu979-sys/multistep-agent/commit/7af9d972b3c80a03968f9e0e663e451be1c8660a))
- **live-run:** seeded=finding, a planted blocking finding the real roles negotiate ([`e1afcaf`](https://github.com/sairambabu979-sys/multistep-agent/commit/e1afcaf3bb6aa0338481e7e61951261003cdfc6c))
- **live-run:** seeded=dispute, a planted Reviewer that never yields ([`27a87bd`](https://github.com/sairambabu979-sys/multistep-agent/commit/27a87bd055f9041c593ad886755a566ae92e3926))
- **live-run:** seeded=code-dispute, a planted true finding for the ladder to uphold ([`460f54c`](https://github.com/sairambabu979-sys/multistep-agent/commit/460f54c059539a138cffc0b48a19f3d1eb44de34))
- run ci and nightly on the actions that moved to Node 24 ([`f89e493`](https://github.com/sairambabu979-sys/multistep-agent/commit/f89e493b1a01f7fe8362a291dd57b0b7969bffa3))
- license the project under MIT ([`029bf9b`](https://github.com/sairambabu979-sys/multistep-agent/commit/029bf9bd19f5abc948175249f1d9e6a34aa9803f))
- **mutmut:** copy README.md and SECURITY.md into the mutation workspace ([`b2af4ad`](https://github.com/sairambabu979-sys/multistep-agent/commit/b2af4adc8a205685a66ce37ef90338cf77e16724))
- **quickstart:** run the README's commands with no stdin ([`67d1a67`](https://github.com/sairambabu979-sys/multistep-agent/commit/67d1a67f1f1d57a46025fc2f1a737dd5b1316b99))
- run each change once, the heavy suite once, and 3.12 only what differs ([`bed8130`](https://github.com/sairambabu979-sys/multistep-agent/commit/bed8130a70ce2f4e4b63efab547139daea2f12ab))
- **deps:** pip-audit is a runtime dependency, as SECURITY_REVIEW runs it by default ([`20bb1f4`](https://github.com/sairambabu979-sys/multistep-agent/commit/20bb1f44e60fe1383b099fa13d462226e6aa0f38))
- pin every action to a commit SHA, kept current by Dependabot ([`2638fdc`](https://github.com/sairambabu979-sys/multistep-agent/commit/2638fdca680f6972c25b4aa78d1c393a706dcf66))

