# 示例项目计划

版本 = v1

需求 R-FIELDS = 表头只包含 id 和 name，保持该顺序。
需求 R-ENC = 文件编码为 UTF-8。
关联 A = R-FIELDS
关联 D = R-ENC
关联 I = R-FIELDS,R-ENC
关联 X = R-FIELDS,R-ENC

范围：生成一行 CSV 表头，只允许 id 和 name。暂不处理数据行。
要求：在空的隔离目录执行。使用 Python 3。每项产物由执行者创建，验收只读。

## 阶段 1 核对字段并导出

| ID | 类型 | 动作 | 开工 | 集成 | 验收 | 命令或人工 | 复验文件 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | 任务 | 写入 fields.txt，内容为 id,name | - | - | 字段顺序正确 | ["python","-c","from pathlib import Path; import sys; sys.exit(Path('fields.txt').read_bytes()!=b'id,name')"] | fields.txt |
| D | 任务 | 将编码名 utf-8 写入 encoding.txt | - | - | 编码名正确 | ["python","-c","from pathlib import Path; import sys; sys.exit(Path('encoding.txt').read_bytes()!=b'utf-8')"] | encoding.txt |
| I | 任务 | 按指定编码和字段生成 out.csv | A,D | - | 仅一行表头 | ["python","-c","from pathlib import Path; import sys; sys.exit(Path('out.csv').read_text().splitlines()!=['id,name'])"] | out.csv |
| X | 整块 | 从用户角度解析导出文件 | - | - | CSV 可按指定编码读取且仅有两列，无数据行 | ["python","-c","import csv,sys; from pathlib import Path; sys.exit(list(csv.reader(open('out.csv',encoding=Path('encoding.txt').read_text())))!=[Path('fields.txt').read_text().split(',')])"] | out.csv,encoding.txt,fields.txt |
