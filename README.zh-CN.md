# LiveAmp 脑电监视器

**[下载 Windows x64 免安装版](https://github.com/TonyHGF/LiveAmp-Monitor/releases/latest/download/LiveAmp-Monitor-Windows-x64.zip)** · [English](README.md) · [版本记录和校验文件](https://github.com/TonyHGF/LiveAmp-Monitor/releases/latest)

通过 Lab Streaming Layer（LSL）接收脑电和事件标记，实时查看波形、头皮地形图、频带功率和信号质量。安装包内含 Python、Qt 和 liblsl，支持 Windows 10/11 x64。

![模拟脑电的实时波形、任务标记、两张头皮图和六个功率面板](docs/monitor.png)

## 第一次打开

1. 下载上面的 **LiveAmp-Monitor-Windows-x64.zip**。GitHub 自动生成的 Source code 压缩包只包含源代码。
2. 右键选择“全部解压”。将 `app` 和 `runtime` 两个文件夹与 **LiveAmp-Monitor.exe** 保存在一起。
3. 双击 **LiveAmp-Monitor.exe**。右上角可切换中文。没有放大器时，点左下角的 **打开模拟演示**。界面应显示 DEMO、16 通道和 250 Hz，波形持续滚动，并交替出现 Cue A 和 Cue B。演示在本地生成信号，不会把数据发到网络。
4. 关闭窗口，再次启动即可选择真实脑电流。

监视器无需另装 Python 或配置环境。本版未做代码签名，下载页附有 [SHA-256 校验文件](https://github.com/TonyHGF/LiveAmp-Monitor/releases/latest/download/SHA256SUMS.txt)。

## 连接真实设备

监视器读取已经发布的 LSL 流。采集电脑需要放大器驱动和 [BrainVision LSL Connector for LiveAmp](https://www.brainproducts.com/downloads/more-software/#lsl)，请从厂商获取。

1. 若 BrainVision Recorder 正占用放大器，先停止记录和监视，断开设备。在连接器中点击 **Scan for Devices**，按序列号选择自己的放大器。检查完阻抗后退出阻抗模式。
2. 初次测试可将采样率设为 **250 Hz**，只勾选实际使用的 EEG 通道，关闭加速度、样本计数和触发通道，点击 **Link**。保持连接器运行。
3. 打开监视器，点击 **扫描 LSL**，选中对应的数据流，也可以手动输入完整流名。同名流只能保留一个。
4. 按下表选择通道标签格式。逐项核对右侧输入列表。需要重排时点击 **全部清除**，按放大器输入顺序依次点击头皮图上的电极。再点同一个位置会取消选择，后续编号随之前移。
5. 勾选 **我已按实际接线核对输入顺序**，点击 **启动监视器**。核对通道数和采样率，确认 LSL 时间不断增加、波形持续更新。

![电极选择及输入顺序核对窗口](docs/setup-zh.png)

| 连接器发送的标签 | 监视器的通道标签格式 |
| --- | --- |
| `EEG 1_1`、`EEG 1_2` 等 | `EEG 1_{n}` |
| `EEG 1`、`EEG 2` 等 | `EEG {n}` |
| `1`、`2` 等 | `{n}` |
| `Fpz`、`FC3`、`C3` 等实际电极名 | `{name}` |

**16 通道示例只用于演示。** 示例中的 C3、C4 分别接入第 6、14 路。请按自己的接线核对每一路。监视器会按头皮位置重排波形，查看通道时以左侧电极名为准。

## 查看信号

窗口高度较小时，点击 **EEG、功率、输出** 标签页切换视图。较大的窗口会同时显示三个区域。点击“暂停”会冻结图形，后台继续接收数据并检查信号。

| 区域 | 使用方法 |
| --- | --- |
| EEG | 切换去均值原始波形与滤波波形，调整每格微伏数和显示时长。默认采用 1–40 Hz 因果带通和 50 Hz 陷波。 |
| Laplacian | 每路信号减去相邻电极的平均值。可用相邻电极少于两个时保留该路信号。 |
| 左侧地形图 | 将每个通道最近 2 秒的频带功率中位数与本通道此前 5 秒作比较。需要约 7 秒连续数据。 |
| 右侧地形图 | 将每路最近 2 秒的功率中位数与所选通道的中位数作比较。点击“通道”可排除部分电极。 |
| 功率 | 每个面板可单独选电极、频带、时间曲线或频谱。默认观察 8–13 Hz 和 13–30 Hz，分析窗为 1 秒，步长为 0.1 秒。 |
| 输出 | 查看信号中断、平直通道、噪声、工频干扰和事件标记。鼠标停在日志文件名上可查看完整路径。 |

地形图以 dB 表示相对变化，白点标出参与计算的电极，其余 10-10 位置按 0 dB 参与插值。有效通道少于三个时地形图留空。监视器不测量阻抗，也不保存原始脑电。需要留存数据时请另外启动记录程序。

## 常见问题

- **等待数据流**。检查连接器是否已 Link、流名是否完全一致、两端网络是否允许 LSL 发现。找不到流时监视器会定期重试。
- **配置错误**。打开“输出”，核对缺失、重复或多出的标签。每个脑电通道都需要单位，支持 V、mV、µV 和 uV。默认 50 Hz 陷波要求采样率高于 100 Hz。
- **有额外通道**。优先在连接器关闭不需要的通道。首次保存真机设置后，可以关闭监视器，编辑 `%LOCALAPPDATA%\LiveAmp-Monitor\montage.yaml` 中的 `ignored`。只有额外三路的标签确实为 x_dir、y_dir、z_dir 时，才填写 `ignored: [x_dir, y_dir, z_dir]`。
- **没有收到数据**。检查电量、无线距离和连接器。若重启发送端后波形仍未恢复，关闭监视器后重新扫描。
- **无 marker 流**。仅看脑电可直接使用。需要标记时，请发布类型为 `Markers` 的单通道字符串流。默认接收 `th-bp-markers` 和 `th-bp-app-markers`。如需改名或自定义事件码，修改免安装版 `app\configs\markers.yaml` 后重启。

设置、上次使用的电极顺序和日志保存在 `%LOCALAPPDATA%\LiveAmp-Monitor`。日志可能包含流名和标记文本，分享前请先检查。关闭程序后重命名此目录即可恢复默认设置。升级时将新版解压到新目录。

[开发与构建说明](README.md#for-developers) · [第三方组件许可](packaging/THIRD_PARTY.md)
