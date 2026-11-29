# 本地地图与图表资源

## 中国省级底图

`china.json` 来自 [Supeset/China-GeoData](https://github.com/Supeset/China-GeoData)，固定提交为 `5822c4c0a0bdfd73327f9454976c8661bfd6ad9f`，原文件是 [`geojson/china_province_full.geojson`](https://github.com/Supeset/China-GeoData/blob/5822c4c0a0bdfd73327f9454976c8661bfd6ad9f/geojson/china_province_full.geojson)。获取日期为 2026-11-01。

上游项目以 MIT 许可证发布，完整版权及许可文本保存在 `CHINA-GEODATA-LICENSE.txt`。上游说明行政区划数据来源于国内地理信息平台。本项目保留原有几何坐标，没有对边界作简化、移动或合并。

文件共 35 个要素，包含 34 个省级行政区及一项南海边界要素。为让 ECharts 有稳定的名称键，原先名称为空、行政代码为 `100000_JD` 的要素命名为“南海诸岛”，原名称保存在 `original_name` 中。另添加根级 `source` 元数据记录来源。除上述名称和元数据以外，内容保持上游数据。

省名使用完整行政区名称，例如“四川省”“重庆市”“广西壮族自治区”“香港特别行政区”。本文件只提供底图，不包含任何省级经营数据。

## 业务地区口径

CSV 的“地区”是公司披露的业务区域，不能把一个业务区域的数值解释成每个省份的实际数值。着色时应明确展示“所属区域指标”，区域统计只计算一次。缺失值、台湾及澳门未披露值应保持为空。

| CSV 地区名称 | CSV 备注明确列出的范围，对应底图 name |
| --- | --- |
| 西南地区 | 云南省、广西壮族自治区、贵州省、四川省、重庆市 |
| 华东地区 | 浙江省、安徽省、江苏省、江西省、上海市 |
| 中部地区 | 山东省、山西省、河南省、陕西省、湖北省、湖南省 |
| 华南地区 | 广东省、海南省、福建省 |
| 中国其他地区 | 备注明确说明“含香港”，对应香港特别行政区；其余范围没有在该备注中逐项列出 |

如果将其余大陆省份划入“中国其他地区”，应将其作为对剩余大陆范围的归组说明，不能声称 CSV 提供了这些省份的独立经营数值。香港不是全国其他地区数值的独立样本。

## Apache ECharts

前端使用固定版本 [Apache ECharts 5.6.0](https://github.com/apache/echarts/tree/5.6.0)，从上游仓库的 `dist/echarts.min.js` 获取，保存在 `../vendor/echarts.min.js`，页面运行时无需请求外部 CDN。

Apache-2.0 许可证、NOTICE 及所包含 d3 子组件的许可文件均保存在 `../vendor/`。上游源码地址为 `https://github.com/apache/echarts`。

| 本地文件 | SHA-256 |
| --- | --- |
| `china.json` | `bb29cb7c1961516d2ab8f23192e9d4e872a4e2951682b3e28d0dd4646991ef22` |
| `../vendor/echarts.min.js` | `bf4a223524e40b77c304bec67e1222cf551f14880cf42c69dc046558e11c07b1` |
