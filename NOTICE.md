# 来源与本地修改

本部署覆盖层基于 [sansan0/TrendRadar](https://github.com/sansan0/TrendRadar)，保留上游 GNU GPL v3 许可，许可全文见 `LICENSE`。原项目 README 保存在仓库根目录，运行镜像版本和摘要固定于 `docker-compose.yml`。

本地修改日期：2026-09-17。修改包括十四天缓存、政经关键词、Discord 极简通知、官方政策与研究源、RSS 跨日去重、东方财富四家公司资讯适配及相应测试。覆盖的上游文件为 `core/analyzer.py`、`storage/local.py`、`notification/batch.py`、`notification/splitter.py` 和 `crawler/rss/fetcher.py`；其余新增模块实现定制功能。具体行为见 `docs/`。

这不是上游项目的官方发行版。定制源码随本分支提供，其余运行源码与依赖来自固定版本的上游镜像。本覆盖层遵循 GPL v3，不附带账户密钥、用户新闻缓存或本地备份。
