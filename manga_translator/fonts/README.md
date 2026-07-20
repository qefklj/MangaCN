# 字体目录

本目录用于放置内置 CJK 字体。

## 默认字体

**NotoSansCJKsc-Regular.otf** - Google Noto Sans CJK 简体中文版

## 下载

若该字体不存在，工具会自动回退到系统 CJK 字体（如 Windows 的微软雅黑/simhei）。

如需使用 Noto Sans CJK SC，请从以下地址下载并放置到本目录：

- 官方：https://github.com/notofonts/noto-cjk/releases
- 文件名：`NotoSansCJKsc-Regular.otf`

或者通过配置文件指定任意字体路径：

```toml
# .manga_translator.toml
font_path = "C:/path/to/your/font.ttf"
```
