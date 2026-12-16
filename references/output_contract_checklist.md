# 结果契约对账

## 读取顺序

从输入根的 case.json 读取 case_id 和 output_contract。若机构另有包装层，先将所需参数整理为工作副本，保留原始标识与来源。对照 task.md 中的文件名、格式、范围、计数口径和问题 ID。脚本只处理常见结构，不能代替工单验收。

- 支持字段名数组、required、required_fields、required_keys、properties、fields、field_types、直接字段映射，以及 schema、json_schema、output_schema、result_schema、result_json 包装。nullable 为 true 或 type 数组含 null 时可接受空值。
- result.json 的 status 按契约枚举选择同义值，_audit/validation.json 保留 completed 或 partial。中置信度锚点、同一作品候选和被拒的精修请求进入 uncertainty，单独出现时不降级。
- optional_fields、optional、optional_keys 可列可选字段。reserved、description、examples 等是说明键。properties 中显式声明的同名业务字段仍按业务字段处理。
- additionalProperties 为 false 时按声明白名单封装，未声明字段保存在旁证。若白名单遗漏平台要求的 case_id，仍保留标识并报告冲突。summary 按 string、array 或默认对象生成。原契约要求却无法映射的键标 null 并列为缺口，不能用虚构值补齐。
- 检查基础类型、enum、嵌套 properties、required 和 items。组合规则、引用、正则、数量与数值边界须另行核验。不支持完整 JSON Schema。

## 两种投影

键为工单字段，值可用核实后的 JSON 常量，或以 $. 开头从已有数据取值。以下示意只适用于工单声明了相应键的情况。

```sh
python3 -B scripts/validate_and_pack.py --work "$W" --output "$O" --projection '{"review_notes":"$.note_cards","file_count":"$.summary.files"}'
printf '%s\n' '{"review_notes":"$.note_cards","file_count":"$.summary.files"}' > "$W/projection.json"
python3 -B scripts/validate_and_pack.py --work "$W" --output "$O" --projection "$W/projection.json"
```

常用数据源包括 documents、directories、metadata、annotations、note_cards、knowledge_graph、versions、duplicates、retrieval_results、evidence、exceptions、artifacts。点号只遍历对象键。不能改变 case_id 或运行状态。附加的手工答案必须逐项引用实际命中、文件哈希和位置，记录复核者的判断与未决项。投影本身写入 _audit/validation.json。脚本不会替人工常量做语义背书。

## 六道检查

|门|复核内容|未通过时|
|---|---|---|
|1|清单、扫描批次、已读文件哈希|重新盘点；directory_unreadable 单列缺口，不虚构目录内容|
|2|批注必需字段、定位、源哈希|对照原页或原记录，保留低置信度|
|3|卡片类型、连续证据与同源锚点|检查审阅追加与原始字段|
|4|边类型、节点、依据、弱边度数|核查词表及版本候选|
|5|受管文件、索引、物化状态和查询批次|保留冲突，在独立空目录重建并重查|
|6|契约映射、白名单和类型|按原始要求补证据并重新投影|

检查点只保存扫描阶段，不声称已通过六道门。正式封装后查 _audit/validation.json 和 result.json。逐项对照真实文件存在性、回答命中和清单。即使六道门全部通过，缺少材料、权限、转写或可验证答案时仍应保留 partial。严格契约若不接受额外状态列，交接时明确指出旁证路径。
