# Support

OpenAgenticFramework is open source under Apache-2.0. This page says where to ask, what is supported,
and what this software deliberately does not do.

## Where to ask

| You want to | Go to |
|---|---|
| Report a bug | An issue on the repository the bug is in. Installing or setting up, or not sure which component? [This repository's issues](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/new?template=bug_report.md) |
| Ask how something works | An issue labelled `question` |
| Report a security problem | **Do not open an issue.** See [`SECURITY.md`](SECURITY.md) |
| Propose a change | An issue first, then a pull request. See [`CONTRIBUTING.md`](CONTRIBUTING.md) |

## What is supported

Community support, on a best-effort basis, through the issue tracker. There is no service-level
agreement and no response-time commitment. Nobody is on call.

Supported configuration: the versions pinned in `release.yaml`, installed as documented, on a host
that meets the documented requirements. A deployment that substitutes a pinned component is still
welcome to file an issue, and please say what you substituted.

## What this does not do yet

Stated plainly, because finding out later is worse.

- **Remote runners do not exist.** The protocol and packaging are designed and no code is written.
- **Model traffic is not guaranteed to stay on your network.** Provider addresses are checked
  centrally, and a private address needs the installation operator to allow it.
- **Air-gapped operation is not supported** and has not been tested.
- **The SDKs and the sample app are not built.** Their specifications exist; their repositories are not public yet.
- **The images are built for 64-bit x86 (amd64) only.** ARM machines, including Macs with Apple
  silicon, cannot run them.
- **Each release lists its known issues** in its notes on the
  [Releases page](https://github.com/OpenAgenticFramework/OpenAgenticFramework/releases).
- **The connector catalogue is small** compared with established automation platforms, and is not
  going to match them on count.

This list is maintained deliberately. If something here is out of date, that is a bug worth filing.

## Commercial support

None is offered today. If that changes it will be announced in the repository, and it will never
move a feature out of this one.
