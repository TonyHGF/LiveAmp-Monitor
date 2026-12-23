# LiveAmp Monitor

**[Download for Windows x64](https://github.com/TonyHGF/LiveAmp-Monitor/releases/latest/download/LiveAmp-Monitor-Windows-x64.zip)** · [中文使用说明](README.zh-CN.md) · [Releases and checksums](https://github.com/TonyHGF/LiveAmp-Monitor/releases/latest)

Monitor and record EEG from a Lab Streaming Layer (LSL) stream. View live traces, scalp maps and band power. **Type a label in advance and press Enter at the event** to place a marker. The Windows ZIP includes Python, Qt and liblsl. Try the full display and recording workflow offline before connecting an amplifier.

![Monitor showing 16 generated EEG channels, two scalp maps, event times and six band-power traces](docs/monitor.png)

## Try it without hardware

1. Download **LiveAmp-Monitor-Windows-x64.zip** from the link above. GitHub's automatic **Source code** archives contain the developer files only.
2. Extract the whole ZIP to a local folder. Keep `app` and `runtime` next to **LiveAmp-Monitor.exe**.
3. Double-click **LiveAmp-Monitor.exe** and select **Open demo**. Look for **DEMO · Synthetic EEG**, 16 channels at 250 Hz, and alternating Cue A and Cue B markers. The demo generates signals locally and never publishes a stream.
4. Close the monitor and launch it again to choose a live source. Use the language selector for English or 简体中文.

The portable build targets Windows 10/11 on x64 PCs. No Python setup, package installation or administrator access is needed for the monitor. This release is unsigned. A [SHA-256 checksum](https://github.com/TonyHGF/LiveAmp-Monitor/releases/latest/download/SHA256SUMS.txt) is available with each build.

## Connect a LiveAmp

The monitor reads an existing LSL stream. For a physical amplifier, set up its driver and the [BrainVision LSL Connector for LiveAmp](https://www.brainproducts.com/downloads/more-software/#lsl) on the acquisition PC. Those vendor tools are separate.

1. If BrainVision Recorder is using the amplifier, stop recording and disconnect it there. Open the connector, select **Scan for Devices**, choose your amplifier and finish any impedance check before streaming.
2. For a first test, enable only the EEG channels in use, choose **250 Hz** and click **Link**. Leave accelerometer, counter and trigger columns out of the EEG stream. Keep the connector running.
3. In LiveAmp Monitor, select **Scan LSL** and choose the EEG stream. You can also enter its exact name. Stop any duplicate publisher using that name.
4. Choose the label pattern below. Check the list against the **physical amplifier input order**. To change it, select **Clear** and click each position in order. Clicking a selected electrode removes it and renumbers the following inputs.
5. Tick **I checked the input order against my cap** and select **Start monitor**. Check the channel count, sample rate and advancing LSL time. Waveforms should scroll continuously.

![Setup with an editable 10-10 montage and input labels](docs/setup-en.png)

| Labels sent by the connector | Channel labels field |
| --- | --- |
| `EEG 1_1`, `EEG 1_2`, … | `EEG 1_{n}` |
| `EEG 1`, `EEG 2`, … | `EEG {n}` |
| `1`, `2`, … | `{n}` |
| `Fpz`, `FC3`, `C3`, … | `{name}` |

The 16-channel layout is an example. In that layout input 6 is C3 and input 14 is C4. Your wiring may differ even at the same channel count. A numbered label alone cannot establish the electrode position. The display sorts traces by scalp position after mapping.

## Record EEG and mark events

1. Wait for incoming samples. Select **Choose folder** or use `%LOCALAPPDATA%\LiveAmp-Monitor\recordings`. Click **Start recording** and look for the red **REC** indicator. Each run gets a new folder.
2. Select **Add marker** to focus the label field. Type a number such as `11` or a label such as `Eyes open`. Nothing is marked yet.
3. **Press Enter when the event happens.** The editor reads the local LSL clock when Qt handles that key press. The marker appears under the trace and is saved with that timestamp. The input stays focused for the next label. Numpad Enter also works. Esc discards a draft. Empty entries, holding Enter and switching focus do not add markers.
4. Click **Stop recording** and wait for the saved count. **Open folder** opens the current or most recent run. You can record again without restarting the monitor.

For example, if you select Add marker at 10 s and press Enter at 13 s, the event is timed at 13 s. The timestamp describes the software key event. No hardware keyboard latency correction is applied. **Pause** freezes the display while recording continues. Demo recordings use the `SIMULATED_` prefix. Demo cues A and B are display examples. Only submitted labels are saved in demo mode.

| File | Contents |
| --- | --- |
| `.vhdr`, `.eeg`, `.vmrk` | BrainVision header, raw EEG in µV and aligned events. Open the header in a compatible reader. Keep all three files together. Numbers such as `11` become `Stimulus,S 11` and text becomes a UTF-8 comment. |
| `.timestamps` | One little-endian float64 LSL timestamp in seconds per multichannel sample. EEG is stored as time-major little-endian float32 values in the selected input order, before any display filtering. |
| `.csv` | Event time (`lsl_time`), manual wall time, code, original label, one-based EEG position, source, alignment status, sample time and difference in milliseconds. External markers retain their own LSL time. |

For each event the recorder finds the first actual sample at or after its LSL time. `sample_delay_ms` reports the difference between those timestamps. A large value can indicate a gap. Stop and window close allow up to two seconds for final samples to arrive. If no matching sample arrives the event stays in the CSV as `unmatched` with a blank position and is omitted from the BrainVision marker file. Check the CSV and timestamps if the monitor reports an incomplete recording.

## Read the display

On shorter windows, use the **EEG**, **Power** and **Outputs** tabs. Larger windows show all panels together. **Pause** freezes the plots while input and quality checks continue.

| View | What to look for |
| --- | --- |
| EEG | Choose mean-removed raw or filtered traces. Change µV per division and the 5, 10 or 30 second span. The default filters are a causal 1–40 Hz band-pass and a 50 Hz notch. |
| Laplacian | Each electrode is compared with its direct grid neighbors. A channel with fewer than two available neighbors keeps its own signal. |
| Left scalp map | Each channel's median band power in the latest 2 seconds relative to its own preceding 5 seconds, in dB. Allow about 7 seconds of continuous data. |
| Right scalp map | The same 2-second power statistic relative to the median across included electrodes. Use **Channels** to exclude electrodes from this comparison. |
| Power | Each panel can show a time trace or a spectrum. Defaults cover 8–13 Hz and 13–30 Hz. Power uses 1-second windows every 0.1 seconds. |
| Outputs | Inspect stream state, markers, flat or noisy electrodes, line noise, signal gaps and other warnings. Hover over the log filename to see its path. |

Dots mark the measured channels included in a map. Other 10-10 positions enter the interpolation at 0 dB. A map needs at least three valid channels. Use your amplifier software to check impedance before streaming.

## Stream settings and troubleshooting

- **Waiting for stream** — Check that the connector is linked, that the exact stream name is unique and that both applications can discover each other on the network. When a source is missing the monitor retries automatically.
- **Configuration error** — Read **Outputs**. Each selected label must occur once. Supply channel units in V, mV or µV (uV also works). Use a regular numeric stream above 100 Hz with the default 50 Hz notch. Correct the source or reopen setup to change the mapping.
- **Extra channels** — Disable unused columns at the source. To deliberately omit labeled non-EEG inputs, close the monitor and edit `ignored` in `%LOCALAPPDATA%\LiveAmp-Monitor\montage.yaml` after the first live setup. For example, use `ignored: [x_dir, y_dir, z_dir]` only if those are the exact extra labels.
- **No samples arriving** — Check amplifier power, the wireless link and the connector. If you restart the publisher and samples do not resume, close the monitor and rescan.
- **Event markers** — Optional single-channel string streams use LSL type `Markers`. The default names are `th-bp-markers` and `th-bp-app-markers`. Edit the names and code descriptions in `app\configs\markers.yaml` in the portable build and restart. EEG works without markers.

Settings and logs live under `%LOCALAPPDATA%\LiveAmp-Monitor`, alongside the default recordings folder. Logs may include stream names and marker text. Keep recordings and logs private. To reset preferences, close the app and move only the INI files, `montage.yaml` and `language.txt` to a backup folder. To update, extract a new release to a fresh folder.

## For developers

The ready-to-run Windows download is above. To work on the source, use 64-bit CPython 3.14 and run in PowerShell from the repository root.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pytest
.\.venv\Scripts\python.exe main.py
.\.venv\Scripts\python.exe main.py --self-test
.\.venv\Scripts\python.exe -m pytest -q
```

The optional `python tests/lsl_loopback.py` test publishes two short-lived synthetic LSL streams. It checks discovery, reordered labels, unit conversion, timestamps, spectra and markers. Run `python tests/recording_loopback.py` to verify an Enter event against the recorded timestamps and BrainVision marker position with a synthetic LSL source. The GUI self-test and unit tests run offline.

To build on Windows x64, check out a release tag and run the commands below with Python 3.11+ and the Windows .NET Framework C# compiler available. The builder verifies each download against [the lock file](packaging/windows.lock.json), runs the bundled interpreter and launcher checks, and writes the ZIP and checksum to `dist`.

```powershell
$tag = git describe --tags --exact-match
py -3 packaging/build_windows.py $tag
```

See [third-party components](packaging/THIRD_PARTY.md) for licenses and corresponding sources, also included as `runtime\THIRD_PARTY.md`. This independent research viewer is unaffiliated with Brain Products.
