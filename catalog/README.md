# 灵感库素材发布目录

[版本清单](manifest.json) 的 `file` 指向当前发布的素材包。插件选择「GitHub 维护版」后，管理员发送 `/灵感更新` 即可检查版本。相同或更低版本不会重复下载。

## 离线导入

1. 打开清单，下载 `file` 指定的 `linggan-年.月.修订号.json` 原始文件。
2. 将文件保存为 `data/plugin_data/astrbot_plugin_linggan/incoming.json`。
3. 选择「导入离线素材包」，保存并重载。发送 `/灵感更新` 后，用 `/灵感状态` 检查素材版本和语义索引。

## 发布新素材

在仓库根目录下使用 Python 3.11 或更高版本。打包工具只读取已准备好的数据，不抓取素材、不调用模型、不自动推送。

1. 准备独立目录，如 `../reviewed`，放入含完整原文的 `bundled_catalog.json` 与已审核的 `semantic.json`。分类须符合插件的 `taxonomy.py`，每条记录的指纹须与原文匹配。姿势的指纹包含对应的深度描述。
2. 将 `semantic.json` 的 `version` 设为更高的 `YYYY.MM.修订号`，如 `2027.01.1`。同一版本对应固定内容。素材不变时无需发版。
3. 运行以下命令。省略 `--source` 时使用仓库根目录的内置素材。

```sh
python tools/build_catalog.py --source ../reviewed
python tools/build_catalog.py --check
```

4. 一次提交新的版本文件和 `catalog/manifest.json`，保留旧文件供仍缓存旧清单的客户端下载。无需修改插件版本。检查主分支的 [原始清单](https://raw.githubusercontent.com/xuanc1120-prog/astrbot_plugin_linggan/main/catalog/manifest.json) 和对应文件能否下载。
5. 以后更新插件内置库时，同步更新根目录的原文、分类、特征缓存和 `taxonomy.py` 中的 `BUNDLED_VERSION`。发布前核对分类覆盖率及 [素材来源与许可](../README.md#素材来源与许可)。

自定义更新源可将清单和对应文件原样部署到可信的 HTTPS 同级目录。保持原始字节不变，服务端应接受 `Accept-Encoding: identity`，直接返回 JSON。
