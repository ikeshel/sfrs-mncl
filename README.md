# mncl (MBS Node Control Library)

Python/PyQt6 desktop tools for managing Super-FRS MBS acquisition nodes,
controlling detector electronics, and monitoring EPICS process variables.

Author: Irakli Keshelashvili <i.keshelashvili@gsi.de>

## Desktop prerequisites

The installer targets Debian/Ubuntu with APT and sudo access. Package names
were checked on Debian 13; other releases may require adjustments.
Use an existing graphical desktop session. Console positioning uses X11 tools
(`wmctrl`, `xdpyinfo`, and `xrandr`); KDE Plasma supplies the panel information
queried through `qdbus6`. Full window control under Wayland is not guaranteed.
The installer does not install or configure a desktop session.

Dependencies are maintained in two commented lists:

- [apt_dependencies.txt](apt_dependencies.txt): desktop system tools and runtime libraries.
- [python_dependencies.txt](python_dependencies.txt): Python packages installed with pip.

`apt_dependencies.txt` is a project convention, read by our installer, rather
than an APT-native requirements format. Keep one package name per line; comments
and blank lines are supported. Python packages belong in the pip list, including
`subprocess-tee` (called `python3-subprocess-tee` in Debian/Ubuntu).

## Installation

From the repository root, preview the commands first if desired:

```bash
./scripts/install_dependencies.sh --dry-run
```

Install as your normal user:

```bash
./scripts/install_dependencies.sh
source .venv/bin/activate
```

The script uses sudo for APT, which presents its normal installation prompt.
It creates or reuses `.venv`, installs the Python dependencies there, and runs
`pip check`. It can be invoked from another directory; paths are resolved from
its location. Re-running it reuses installed packages, but the dependency
lists do not pin versions and are not a reproducible lockfile.

To update only the Python dependencies later:

```bash
.venv/bin/python -m pip install -r python_dependencies.txt
```

## Configuration and launch

Review `config/mbs_nodes.yaml` and `config/node_screens.yaml` before connecting.
The console launcher uses the same `config/mbs_nodes.yaml` host list as the managers.
Legacy shell helpers still use `config/list_of_nodes.conf`; screen helpers use
`config/list_of_screens.conf`. Keep these consistent with the YAML configuration.
Some scripts contain site-specific usernames, hostnames, and paths that must be
adapted to your installation.

The `Main` sheet in `Detector Node MBS PC assignment.xlsx` gives the final
assignments for 14 SCIFI nodes as of 2026-12-07. The inventory also contains
2 MUSIC nodes and 3 PLSCI PCs.
TimeSorter keeps its existing assignment. Only `x86l-132` is currently available
for PLSCI; the planned `x86l-208` and `x86l-209` entries have `active: false`.
The workbook's alternative `x86l-212` has not replaced `x86l-132` yet. Inactive
nodes are excluded from group startup and console opening, and cannot start
IOCs through the remote screen helper. Enable their YAML entries when commissioned.
FPF4/FMF1 share the planned `x86l-209` node; FMF2/FMF3/FHF1 share the current
`x86l-132` node. Their additional detector names are listed as
`aliases` in `mbs_nodes.yaml`. Clicking any of those regions toggles the same
manager, and `--node` accepts the aliases too. Each PC appears once in menus
and bulk operations. Restart open managers after changing node assignments.

The desktop console shortcuts and `bin/start_konsoles.sh` select nodes from
YAML using `--nodes all`, so they follow future distribution updates as well.
`--screens all` selects every configured screen, with MUSIC-only IOC filtering
applied when opening consoles.

Run applications from the repository root so relative configuration and image
paths resolve correctly:

```bash
source .venv/bin/activate
python mbs_node_manager.py
```

The default manager window shows the TimeSorter node. Its bottom row has three
equal-width buttons, **MUSIC**, **PLSCI**, and **SCIFI**, which open the respective
node windows. Clicking a button again raises the existing window.
Each detector window has a **TimeSorter** action in its top menu bar to open
the main window or bring it forward if it is already open.

To select one or more windows directly (names are case-insensitive):

```bash
python mbs_node_manager.py MUSIC
python mbs_node_manager.py PLSCI
python mbs_node_manager.py SCIFI
./mbs_node_manager.py music plsci
python mbs_node_manager.py all
```

`all` opens four separate windows: TimeSorter, MUSIC, PLSCI, and SCIFI.
Multiple names open only the requested systems; repeated names reuse the same window.
Nodes are grouped from their existing `directory` or `node_name` values in
`config/mbs_nodes.yaml`, including numbered names such as `SCIFI3` and `SCIFI4`.
The equipment label (`host_name`, with `text35` / `X86-XXX` as fallbacks) in `intel_music.svg`
and `intel_x86.svg` displays each node's `host_name` at runtime. The shared SVG
files remain unchanged. The dashboard link shows `sfrs_chamber` from the node
configuration, falling back to the directory for nodes such as TimeSorter that
have no chamber. The full directory and hostname remain available in its tooltip.
The SVG text object `whiterabbit_id` (also accepting `whiterubbit_id`) shows
`WR: <WR_SUBSYSTEM_ID>` from the node's
MURX configuration, replacing the separate subsystem label. It is hidden for TimeSorter.
The window opens before SSH checks begin. Each PC's `led_power` starts gray,
then blinks green when SSH is reachable or red when it is unreachable.
PCs are checked independently, so a rebooting PC does not delay the others.
The WR label shows a dash until the configuration arrives and refreshes
after reconnection. Each dashboard loads the first time you open it.
Each window's menus control only its own nodes and its position is saved
separately. Normal window resizing preserves the width-to-height ratio of its
saved size. Without a saved geometry file, the initial layout uses each node
SVG's original dimensions, plus the menu, margins, spacing and launcher buttons.
That initial window ratio is then preserved. Dragging a side adjusts the
other dimension automatically; maximized/fullscreen windows follow the desktop.
On X11, the window manager enforces this ratio directly during resizing. Other
platforms use a deferred size correction. SVG backgrounds are repainted during
resizing so previous image positions do not leave fragments behind.
Closing one window leaves the others open; it can be reopened from
TimeSorter. Opening a window does not automatically start acquisition processes.

Run `python super_frs_manager.py` for the clickable SuperFRS diagram. Clicking a
named detector rectangle opens that node's manager. Clicking again closes the
manager and its dashboard. SVG object IDs match the `directory` fields in
`config/mbs_nodes.yaml`; Inkscape labels are also supported when the object has a
generated ID such as `rect1-6`, including the PLSCI regions. Hovering a detector link
shows a popup with the node name and its MBS PC hostname; planned nodes are marked inactive.
Shared detector links show the same PC assignment. Objects without
a matching configuration report that they are not configured. Each individual
node window saves its own geometry and runs in a separate process. Closing the
overview leaves all node managers and their dashboards open. After reopening the
overview, clicking a detector with a running manager closes it. The **Opened nodes**
menu controls running individual node managers for this repository and desktop session.
Each node manager has separate log files under `logs/`.
The **Time sorter** action in the overview's top menu bar opens its independent
main window or brings it forward if already running.
The overview's **MUSIC**, **PLSCI**, and **SCIFI** menus each have **Open all nodes**,
**Close all nodes**, and a checkbox for every configured node. Checking an item
opens its individual manager; unchecking closes that manager and its dashboard.
The checkboxes update when managers are opened or closed separately.
Console checkboxes also refresh every second using the local window titles
(`ikeshel@<host>_<screen>`), including consoles opened or closed outside the manager.
The **Open/Close node konsoles** and **Open/Close all konsoles** items are checked
only when all console windows they control are open. Window checks run in the
background through `wmctrl`; a failed check leaves the previous state unchanged.
Console positions are kept inside individual monitors and the desktop work area.
Opening an existing console brings it to the current desktop and repositions it
without launching a duplicate. Console launcher failures are printed to stderr.

**Open screens** creates the following remote GNU Screen sessions and starts
the corresponding IOCs. **Open/Close node konsoles** uses the same selection:

| Nodes | Screens |
| --- | --- |
| MUSIC | `com`, `mbs`, `web`, `ioc_mbs`, `ioc_nhv`, `ioc_phv` |
| TimeSorter, PLSCI, SCIFI | `com`, `mbs`, `web`, `ioc_mbs` |

The MBS PC monitoring IOC starts in `ioc_mbs` on every node. MUSIC nodes also
start the NHV and PHV IOCs in their corresponding screens. Opening a console
also prepares the screens. For [supervised IOCs](#automatic-ioc-crash-recovery),
opening a console only attaches to an existing session. **Open screens** starts
the selected services. The helper reuses existing IOCs and reports a conflict
if an IOC is already running outside its intended screen.
MBS acquisition and WebMBS retain their separate start actions.

**Kill screens** requests an intentional stop for each supervised IOC through
systemd, then closes the remaining configured sessions, including old NHV/PHV
sessions on non-MUSIC PCs. It never directly kills a service-owned session.
Closing all consoles also includes any old HV consoles; checkbox status only
requires the screens applicable to that node. Closing a console or manager window
leaves the remote processes running. Stopping an HV IOC stops its software connection;
it does not issue a command to switch off the hardware HV outputs.

An individual manager can also be launched directly:

```bash
./mbs_node_manager.py --node FHF1_SCIFI3
```

Other entry points include `tamex.py`, `mdpp.py`,
`scifi.py`, and `pulser.py`. For example:

```bash
python pulser.py --node x86l-132
```

The existing desktop launchers assume `$HOME/sfrs-mncl` and use the system
Python through the scripts' shebangs. To use `.venv` from a desktop launcher,
set its `Exec` to the absolute path of `.venv/bin/python` followed by the
application's absolute path, and its `Path` to the repository root.

## Remote MBS nodes and hardware

The desktop installer does not provision remote acquisition nodes. They need:

- An SSH server, a configured login account, and SSH access from the desktop.
- GNU Screen (`screen`) and the C shell required by remote helper scripts.
- Python 3.9+ and PyYAML (`python3-yaml` on Debian/Ubuntu) for screen/IOC management.
- The site-specific MBS/DABC software, configuration, and hardware drivers.
- `gosipcmd` for register access; its path is configured in `package/ssh_commander.py`.
- The relevant EPICS IOCs and process variables for monitoring scripts and panels.

Remote scripts also assume particular repository and detector directories.
Check these paths and the EPICS network setup with the acquisition environment.
Tools such as `gosipcmd` and the MBS installation are supplied by that environment,
not by the desktop dependency lists.

Update this checkout at `~/sfrs-mncl` on each remote PC too. Configure IOC paths,
commands, and environments in `config/screen_iocs.yaml` there. The defaults are:

| Screen | Nodes | Working directory | Command | CA server port |
| --- | --- | --- | --- | --- |
| `ioc_mbs` | All | `~/sfrs-mbspc-ioc` | `bin/linux-x86_64/mbspc iocBoot/st.cmd` | 5064 |
| `ioc_nhv` | MUSIC | `~/EPICS/iocs/sfrs-music-ndt1470-ioc` | `./run.sh` | 5068 |
| `ioc_phv` | MUSIC | `~/EPICS/iocs/sfrs-music-n1410-ioc` | `./run.sh` | 5066 |

The MUSIC launchers select each host's chamber and serial device. Install/build
these IOCs separately and adjust the paths if the remote installations differ.
The helper identifies the node group using `config/mbs_nodes.yaml` and the short
hostname; the node manager and console launcher pass its group explicitly.
Non-MUSIC nodes do not create NHV/PHV screens. IOC console logs are in
`logs/<hostname>_<screen>.log` on the remote PC. Helpers can also be run directly
on that PC:

```bash
~/sfrs-mncl/bin/check_screens.csh
~/sfrs-mncl/bin/kill_screens.csh
```

The `.csh` filenames are retained for existing callers; these two wrappers now
use `/bin/sh` to invoke the shared Python helper.

### Automatic IOC crash recovery

The optional [user service](systemd/sfrs-ioc@.service) supervises one IOC in
one interactive GNU Screen session. Nodes without this installation keep the
original on-demand Screen workflow. The installer leaves MBS acquisition and
WebMBS under their existing controls.

#### Boot and logout on the MBS PCs

Each PC runs its own systemd user manager for `ikeshel`, even when every PC
mounts the same home directory. `systemctl --user is-system-running` reports
the manager's state **now**. With `Linger=no` the first login normally starts
the manager, and the last logout can stop it along with its services.
[Lingering](https://manpages.debian.org/bookworm/systemd/loginctl.1.en.html)
starts the manager at boot and keeps it available after logout. Enabling an IOC
selects it for startup. The unit's restart policy handles later crashes.

On each selected PC, check lingering and enable it once if the site permits it.
Keep this out of the shared `.bashrc`. Boot must work before anyone opens a shell.

```bash
loginctl show-user ikeshel -p Linger
loginctl enable-linger ikeshel
loginctl show-user ikeshel -p Linger
```

Check again after the next planned network boot. If the setting is denied or
resets, ask the administrator to persist it for the MBS PCs. The shared home
must also be mounted when the user manager starts. Review other enabled user
services in that home, as they can also start at boot.

#### Install on a selected PC

For a single service, run `./scripts/install_service.sh --dry-run` from the
corresponding built IOC project, then omit `--dry-run` to enable and start it.
Each project calls this checkout's `scripts/install_ioc_services.py` with
`--project-ioc` and its own Screen name. The installer checks the node assignment
and that the project directory matches `config/screen_iocs.yaml`. On MUSIC PCs
this allows PHV and NHV to be enrolled independently. Starting NHV writes its
configured ramp rates. The existing all-IOC and monitoring-only commands below
also remain available.

Run as `ikeshel` in the shared checkout. Start with one monitoring IOC, for
example on X86L-235. The dry run checks the host, user manager, lingering,
executable and conflicting processes or Screen sessions.

```bash
cd ~/sfrs-mncl
./scripts/install_ioc_services.py --dry-run --mbs-only
```

For a manual IOC, arrange a maintenance window, exit its EPICS shell and
close the remaining shell in that IOC's Screen. The installer refuses to take
over an unmanaged instance. Once the checks pass, install and start it.

```bash
./scripts/install_ioc_services.py --mbs-only
systemctl --user status sfrs-ioc@ioc_mbs.service
screen -x ioc_mbs
```

Detach with **Ctrl+A**, then **d**. Typing `exit` at the EPICS prompt triggers
recovery. Use `systemctl --user stop sfrs-ioc@ioc_mbs.service` for an intentional
stop. **Open screens** or `systemctl --user start` starts it again. A stop leaves
the service enabled for the next boot.

- Run the installer on each selected PC. The unit and enablement links are
  shared. Each PC checks for its own file under
  `~/.config/sfrs-mncl/iocs/<short-hostname>/<screen>` before starting an IOC.
  Preserve hostname case. Avoid `systemctl --user disable` on a shared home
  when the intention is to stop just one PC, since it removes a shared link.
- Omit `--mbs-only` to include `ioc_nhv` and `ioc_phv` on MUSIC PCs. Check
  their startup and device configuration before enabling unattended recovery.
  Reinstalling reuses running services. Inactive and unknown hosts are rejected.
- If lingering is unavailable, `--allow-no-linger` explicitly allows login-based
  supervision. Recovery lasts only while that PC's user manager is running.
- User services do not read `.bashrc`. Put host-specific variables such as
  `MBSPC_CONFIG=/absolute/path/to/host.cmd` in the optional file
  `~/.config/sfrs-mncl/iocs/<short-hostname>/ioc_mbs.env`. Variables specified
  in `config/screen_iocs.yaml` take precedence.

#### Monitor the nodes from the Super FRS Detector Manager

Update the desktop and the shared `~/sfrs-mncl` checkout. Run
`./super_frs_manager.py` on the desktop. For already installed services, leave
**Recover after reboot** checked for one successful check **before** the next
reboot. This records the current boot ID and lingering state on each enrolled
PC. New installations record them during installation.

The overview checks active hosts in the background when opened and 30 seconds
after each scan finishes. Use **Check IOCs** to refresh sooner. The color of
each detector's 2-pixel border shows its status. Hover over a detector or the Time sorter
frame to see uptime, service states, lingering
and errors. Shared detectors count as one PC in the legend.

| Indicator | What the check found |
| --- | --- |
| Green | The host's MBSPC uptime PV responded without an alarm. Any reported managed IOC units are active. |
| Amber | The PC responded but an IOC, service or EPICS check needs attention. |
| Red | Neither SSH nor the EPICS check established reachability. |
| Gray | The PC is configured as inactive and receives no queries. |
| Blue | The first check is pending. |

Each probe targets `SFRS:<HOST>:MBSPC:UPTIME` directly at `<host>:5064`.
On MUSIC PCs the same query also includes `<host>:5068` for installations
where NHV still uses 5064 and MBSPC uses 5068.
The desktop needs `caget` on PATH, in EPICS Base, or under
`~/EPICS/base-*/bin/linux-x86_64`. MUSIC HV indicators use the reported
service states. The monitor does not read or write HV settings. A green
indicator with an SSH error means the PV responded but recovery could not be
verified. Configure passwordless SSH as `ikeshel` and verify the host keys on
the desktop before relying on recovery.

**Recover after reboot** is enabled by default for each overview session. On
a confirmed new boot the remote helper can restore previously enabled
lingering and request one start per eligible IOC. It requires the host's
installation marker, an enabled unit and evidence that it has never started
this boot. An ordinary network interruption, a stopped IOC on the same boot,
a failed unit or a missing PV alone does not trigger a restart. The helper
never provisions new services, clears failure limits or starts MBS or WebMBS.
Local systemd handles crashes independently of the desktop.

Clear the checkbox to stop sending recovery requests. Status checks still use
SSH, which can start the user manager on login. To test unattended boot, close
the overview before rebooting and read the uptime PV from the desktop before
opening any SSH session. For an on-node diagnostic report without a recovery
request, run `python3 ~/sfrs-mncl/scripts/ioc_health.py`.

#### Check recovery

The supervisor watches the IOC executable even if another Screen window stays
open. It reports process readiness, which does not establish EPICS PV health.
On unexpected exit systemd waits five seconds before retrying and allows five
starts in 60 seconds. A duplicate instance or invalid configuration (exit 78)
requires operator intervention. Inspect the console log in
`~/sfrs-mncl/logs/<hostname>_<screen>.log` and the service journal.

```bash
systemctl --user show sfrs-ioc@ioc_mbs.service -p ActiveState -p NRestarts
journalctl --user -u sfrs-ioc@ioc_mbs.service -b -n 50
```

After correcting a repeated failure, clear the start limit with
`systemctl --user reset-failed sfrs-ioc@ioc_mbs.service` and start the service.

### Other remote tools

The legacy demonstration `scripts/dbus_konsole_tabs.sh` calls `qdbus`, whereas
`konsole_manager.py` uses `qdbus6`. The default dependency list supplies `qdbus6`;
adapt the legacy demo or install the matching older tool if you need it.

## Regenerating UI code

Activate `.venv` and run `make` to regenerate the Python UI modules from the
Qt Designer `.ui` files in `gui/` using `pyuic6`:

```bash
source .venv/bin/activate
make
```
