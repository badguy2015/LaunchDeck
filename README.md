<div align="center">

# 启航 LaunchDeck

**在一个本地工作台里打开网站、进入项目目录、运行常用脚本。**

Windows · Python 3.10+ · 仅用标准库 · v1.0.0

[快速启动](#快速启动) · [使用手册](READ.md) · [更新日志](CHANGELOG.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/launchdeck-dark.png">
  <img src="docs/launchdeck-light.png" alt="启航工作台，左侧可切换分类与主题，右侧展示常用入口和其他入口" width="100%">
</picture>

</div>

## 快速启动

在 Windows 上安装 Python 3.10 或更高版本。下载并解压仓库，或克隆到本地，然后在包含 `app.py` 的目录打开 PowerShell。

```powershell
python app.py
```

1. 打开终端打印的地址，通常是 `http://127.0.0.1:8765/`。保留终端窗口。
2. 点击「验证脚本运行」并确认。日志显示「脚本运行正常。」和「退出码 0」即表示启动成功。
3. 点击「新增入口」，填入常用网址、文件夹或脚本路径。点击卡片右上角「⋯」可将它置顶。

在启动终端按 `Ctrl+C` 停止服务。直接双击 `index.html` 无法调用本地功能。

## 日常使用

| 想做什么 | 怎么操作 |
| --- | --- |
| 找到入口 | 按 `Ctrl+K`，按名称、分类、描述或路径搜索。清空后回到原视图。 |
| 整理项目 | 将网站、脚本和文件夹放入同一分类。通过「⋯」编辑、克隆或删除，排序值越小越靠前。 |
| 运行脚本 | 点击 `.py`、`.ps1` 或 `.bat` 入口，查看输出和退出码。关闭日志窗口后可从卡片重新打开。 |
| 切换外观 | 在侧栏选择浅色、深色或跟随系统，偏好保存在当前浏览器。 |

脚本最多同时运行两个，单个任务限时 120 秒。脚本使用当前用户权限，建议开启运行前确认，只执行可信脚本。服务仅监听本机，加载网站图标时浏览器可能访问目标站点。

## 固定端口和独立工作空间

默认依次尝试 8765、8766 和系统分配的空闲端口。使用 `-p` 固定端口后，端口被占用会报错退出。以下示例任选其一。

```powershell
# 固定端口，使用默认数据目录
python app.py --port 8888

# 指定个人数据目录
python app.py --data-dir "D:\LaunchDeckData"

# 同时指定端口和工作空间
python app.py -p 9999 -d "D:\Personal Space"
```

## 配置和备份

- **首次使用**　程序从[公共模板](config/entries.example.json)创建 `data/entries.json`。旧版升级时，默认目录优先迁移项目根目录的旧配置并保留原件。
- **日常修改**　每次网页写入前自动备份，数据目录下的 `backups/` 保留最近 20 份快照。备份失败时取消写入。
- **换电脑**　先停止服务，复制实际数据目录，并另行迁移目标脚本和依赖。个人数据已从 Git 排除，克隆仓库不会恢复个人入口。

详见[备份、恢复与迁移](READ.md#4-备份恢复与迁移)。

## 开发与测试

后端使用 Python 标准库，前端使用原生 HTML、CSS 和 JavaScript。`app.py` 提供本地接口和脚本执行，`storage.py` 处理配置校验、写入和备份，`index.html` 是正式页面。

```powershell
python -m unittest -v test_storage
```

存储测试使用临时目录。更多操作说明与接口清单见[项目手册](READ.md)。
