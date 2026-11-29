# 霸王茶姬销量可视化

一个用 Python、Flask、MySQL 和 Apache ECharts 实现的销售分析项目。练习部分按 B 站教程的分析主题实现，项目同时保留了可追溯至原文的公司经营披露看板。

[在线演示](https://2414920381.github.io/chagee-sales-dashboard/) · [B 站教程](https://www.bilibili.com/video/BV12i876qEhb/)

## 两个数据页面

| 页面 | 数据来源 | 可查看内容 |
| --- | --- | --- |
| 公开经营披露 | 维护于 `data/bawangchaji.csv` 的 898 条公开资料整理记录，保留 27 个字段和来源链接 | 营业收入、终端 GMV、期末门店数、已披露杯量、季度和年度同比、中国地区热力图、收入结构、数据检索与 CSV 导出 |
| 模拟订单分析 | `backend/orders.py` 生成 2024–2025 年、15 个城市、8 个单品和 4 种品类的教学样本，一行是一笔已支付的单品订单 | 销售额、杯数、订单数、会员订单占比、月度趋势、单品排名、品类占比、城市排名、季节与天气、活动、城市 × 单品热力图、节假日与折扣 |

**披露口径**　总销量仅取同期间、同地区、同经营模式且单位为杯的全品牌汇总披露。缺失显示为“未披露”。门店数取期末存量，地区热力图按公司五大业务地区分组。收入为公司营业收入，GMV 是披露口径下的终端销售额。

**模拟口径**　每笔订单包含杯数、标价、实付额、会员状态和活动等字段。金额以分存储，页面转换为元。会员占比按订单计数，天气、活动与节假日比较采用单均指标。所有模拟业绩和折扣均为教学数据。

## 用 MySQL 本地运行

需要 Python 3.11+ 和 MySQL 8.4+。在自己的 MySQL 实例中建立项目库与项目账号，修改示例密码后执行。

```sql
CREATE DATABASE IF NOT EXISTS bawangchaji CHARACTER SET utf8mb4;
CREATE USER IF NOT EXISTS 'chagee'@'localhost' IDENTIFIED BY 'replace-with-your-own-password';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, CREATE TEMPORARY TABLES
ON bawangchaji.* TO 'chagee'@'localhost';
```

从仓库根目录执行。环境变量会交给 Flask 进程，输入密码时终端不会回显。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

export DATA_STORAGE=mysql
export MYSQL_HOST=127.0.0.1
export MYSQL_PORT=3306
export MYSQL_DATABASE=bawangchaji
export MYSQL_USER=chagee
printf 'MySQL password: '
read -rs MYSQL_PASSWORD
printf '\n'
export MYSQL_PASSWORD

python main.py
```

浏览器访问 `http://127.0.0.1:8080/`。如使用 Unix socket，可设置 `MYSQL_UNIX_SOCKET`。默认监听本机，端口可用 `APP_PORT` 调整。无需安装 MySQL 时也可以用 `DATA_STORAGE=sqlite python main.py` 打开本地演示。

首次启动会校验并导入公开披露 CSV。修改 CSV 后，页面定期检查数据版本，自动重新加载。重复记录 ID、缺列或数值无效会中止导入，保留上次有效数据。模拟订单写入独立的 `sample_orders` 表，由 SQL 按筛选范围聚合。使用 GitHub Pages 打开时，图表、筛选和披露导出由发布快照提供。

## 接口与验证

| 接口 | 参数 |
| --- | --- |
| `GET /api/dashboard` | `period`、`region`、`mode`、`record_scope` |
| `GET /api/data-version` | 返回 CSV 版本、更新时间及记录数 |
| `GET /api/orders` | `year`、`city`，返回模拟订单聚合结果 |

```bash
python -m unittest discover -s backend -p 'test_*.py' -v
node --check frontend/js/charts.js
node --check frontend/js/orders.js
python scripts/build_preview.py dist
python -m http.server 8081 --directory dist
```

可选 MySQL 集成测试使用独立的空库，测试账号需要该库的 `DROP` 和 `TRIGGER` 权限。连接配置同上，设置 `MYSQL_TEST_DATABASE` 为该测试库后运行同一组测试。静态构建需指定空目录，输出可作为 GitHub Pages 的发布目录。

每条公开披露的原文链接可在数据明细中查看。地图及第三方库版本与许可见 [前端素材说明](frontend/assets/README.md)。
