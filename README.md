# s3-upload

CLI 工具，上传文件到 S3 兼容的对象存储，并生成公开访问 URL。

> 本项目由 **deepseek-v4-pro** 辅助完成。

## 安装

```bash
uv tool install .
```

依赖 Python ≥ 3.11。

## 配置

```bash
s3-upload init
```

交互式填写 S3 端点、凭据、Bucket、公开 URL 前缀。配置写入 `~/.config/s3_upload.toml`（权限 600）。

## 用法

```bash
# 上传文件（按日期自动组织：YYYY/MM/DD/文件名）
s3-upload upload screenshot.png
s3-upload upload screenshot.png -n custom-name.png

# 从剪贴板上传（自动检测图片或文件路径）
s3-upload clip
s3-upload clip -n custom-name.png

# 查看上传历史
s3-upload history
s3-upload history -n 10

# 删除已上传文件（通过 URL）
s3-upload delete https://cdn.example.com/2026/05/09/screenshot.png

# 查看/修改配置
s3-upload config show
s3-upload config set url.public_prefix https://new-cdn.example.com
s3-upload config get s3.bucket
```

## 功能

- **自动日期组织** — 上传到 S3 的文件按 `YYYY/MM/DD/原始文件名.ext` 路径存放
- **剪贴板支持** — 自动检测 Wayland（wl-clipboard）和 X11（xclip）环境，识别图片类型（PNG / JPEG / GIF / WebP / BMP）或文件路径
- **上传历史** — 记录保存到 `~/.local/share/s3_upload/history.json`，可查看、删除
- **S3 兼容** — 基于 boto3，支持任意 S3 兼容端点（Cloudflare R2、MinIO 等）
- **凭证保护** — 配置文件 `chmod 600`，`config show` 时密钥自动遮蔽

## 文件

| 路径 | 说明 |
|------|------|
| `~/.config/s3_upload.toml` | 配置文件（600 权限） |
| `~/.local/share/s3_upload/history.json` | 上传历史 |

## License

MIT
