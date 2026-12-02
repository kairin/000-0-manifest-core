# 000-0-manifest-core

Public setup guide for a new device. It shows how the core repositories fit together. The private repository inventory is kept elsewhere.

```mermaid
flowchart TB
    subgraph Rules["Rules and navigation"]
        W["000-0-workspace<br/>Shared policies, procedures and architecture"]
        M["000-0-manifest-core<br/>Public setup guide and bootstrap script"]
        S["000-0-ASD-STE100<br/>Writing standards and prose checker"]
    end

    subgraph Operations["Machine setup and automation"]
        A["000-0-ai<br/>AI configuration, skills, safeguards<br/>and update command"]
        D["000-0-dotfiles<br/>Machine and Bash setup<br/>Development-tool catalog, doctor and installer"]
        P["000-0-password<br/>Encrypted secrets and with-secret"]
    end

    subgraph Specialist["Terminal and database guidance"]
        G["000-0-ghostty<br/>Terminal configuration and integration"]
        TM["000-0-tmux-cheat-sheet<br/>Persistent terminal and agent sessions"]
        T["000-0-tables<br/>Database stack, research and reusable patterns"]
    end

    W -. "shared policies" .-> Operations
    W -. "shared policies" .-> Specialist
    M -. "points new devices to setup" .-> W
    S -. "writing standards" .-> W
    S -. "source for ste-writing skill" .-> A

    A -->|"calls development-tool checks and repairs"| D
    A -->|"builds Ghostty, installs Kitty and checks configuration"| G

    D -. "Bash integration and fonts" .-> G
    D -. "provides tmux" .-> TM
    TM -. "guidance for running agent sessions" .-> A

    P -. "secrets when required" .-> A
    P -. "credentials when required" .-> T
```

## Core repository connections

Solid arrows show operational connections. Dotted arrows show guidance, navigation, or support.


Workspace policies and STE writing rules apply to all ten core repositories. The new-device bootstrap script prepares a blank computer to run the update command.

## Bootstrap

Run this on a new device. Run it in a terminal, so `sudo` and `gh` can ask for input:

```sh
sh -c "$(curl -fsSL https://raw.githubusercontent.com/kairin/000-0-manifest-core/main/scripts/bootstrap.sh)"
```

The script supports Debian and Ubuntu (APT), and Fedora, RHEL and Fedora Asahi Remix (DNF), on x86_64 or aarch64. On other devices it prints "skipped" and changes nothing.

- **Run 1.** Installs only the missing tools among `git`, `gh` and Python 3.12 or newer, with one `sudo` call from the package repositories already configured. It never adds a repository. Then it prints `Run: gh auth login`. Sign in, then run the same command again.
- **Run 2.** When signed in, clones `000-0-ai` into `~/Apps` (or `APPS_ROOT`) if it is absent, and never changes an existing folder. It installs the newest published `update-v*` release at its exact tag, then starts `update`. The installed `update` clones the other core repositories.

The script writes no Git configuration and runs no provider sign-in. Set your Git identity yourself.

SHA-256 of `scripts/bootstrap.sh`: `7e14ae211a962dbfb47a2156781c38b628712c5ff4c558fc7f8996095d8ed342`
