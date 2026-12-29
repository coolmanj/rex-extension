# Mac Rex File Tree

Mac [Rex](https://www.superlogical.com/rex) 终端的右侧栏文件树插件：自动跟随当前终端工作目录，点击文件弹出独立预览窗口。

![Rex File Tree 右侧栏效果](./MSnip-20261229-091703-401.png)

![独立文件预览窗口](./MSnip-20261229-091728-796.png)

## 环境要求

- macOS
- Rex Terminal
- Python 3
- `swiftc`（Xcode Command Line Tools，安装时用于自动编译独立预览窗口）

## 安装

### 一键安装

```bash
git clone --depth 1 https://github.com/coolmanj/rex-extension.git /tmp/rex-extension && /tmp/rex-extension/install.sh && rm -rf /tmp/rex-extension
```

### Clone 安装

```bash
git clone https://github.com/coolmanj/rex-extension.git
cd rex-extension
./install.sh
```

开发模式（软链接安装，修改源码后直接生效）：

```bash
./install.sh --link
```

`install.sh` 会自动编译预览程序、将插件安装到 `~/.config/rex/plugins/filetree`、写入 `~/.config/rex/init.lua` 并重载 Rex 配置。

### 卸载

```bash
./install.sh uninstall
```

若已删除本地仓库，手动执行 `rm -rf ~/.config/rex/plugins/filetree`，并移除 `~/.config/rex/init.lua` 中 `-- >>> filetree >>>` 与 `-- <<< filetree <<<` 之间的内容后执行 `rex config reload`。

## 使用方法

在 Rex 中按 **`Shift + Cmd + E`**（或在命令面板执行 `File Tree: Toggle Sidebar`）切换打开/关闭右侧文件树侧栏。

### 鼠标操作

- **单击目录**：展开 / 折叠
- **单击文件**：弹出独立预览窗口（再次点击其他文件在同一窗口内切换；`.html` / `.htm` / `.xhtml` 直接用系统默认浏览器打开）
- **滚轮上下**：滚动文件树

### 侧栏快捷键

| 按键 | 功能 |
| --- | --- |
| `Shift + Cmd + E` | 打开 / 关闭侧栏 |
| `j` / `k` / `↑` / `↓` | 上下移动 |
| `Enter` / `l` / `→` | 预览文件 / 展开目录 |
| `h` / `←` | 折叠目录 / 跳到上级目录 |
| `Space` | 展开 / 折叠目录 |
| `o` | 用系统默认应用打开 |
| `.` | 显示 / 隐藏点文件 |
| `r` | 手动刷新 |
| `c` | 全部折叠 |
| `g` / `G` | 跳到顶部 / 底部 |
| `Esc` / `Tab` | 焦点返回终端 |
| `?` | 显示 / 隐藏帮助 |
| `q` | 关闭侧栏 |

### 预览窗口快捷键

| 按键 | 功能 |
| --- | --- |
| `⌘↩` / `⌘⇧F` / 双击标题栏 | 最大化 / 还原窗口 |
| `Esc` / `⌘W` | 关闭预览窗口 |
| `⌘O` | 用系统默认应用打开 |
| `⌘+` / `⌘-` / `⌘0` | 放大 / 缩小 / 适应窗口（PDF、图片） |
| `⌘F` | 页内查找（代码、Markdown、CSV） |

## 可选配置

如需自定义，在 `~/.config/rex/init.lua` 的 `setup({...})` 中传入选项后执行 `rex config reload`：

```lua
dofile(os.getenv("HOME") .. "/.config/rex/plugins/filetree/init.lua").setup({
  key = "shift+cmd+e",   -- 切换侧栏快捷键，设为 false 可禁用
  width_px = 500,        -- 侧栏宽度（像素），设为 0 关闭自动保持宽度
  show_hidden = false,   -- 是否默认显示隐藏文件
  open_mode = "preview", -- "preview"（独立预览窗口）| "system" | "split" | "tab"
})
```
