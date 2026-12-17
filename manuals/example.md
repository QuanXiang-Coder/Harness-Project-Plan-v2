# 最小项目示例

在独立业务目录练习，不将示例作为真实项目需求。下面命令省略公共前缀 python -X utf8 安装目录/core/hpp.py --project-root 业务根。JSON 文件保存在业务根以外或草案目录中，避免覆盖真实产物。

1. start --init 建库。将用户原话“编号必须为 P01”存入 UTF-8 文件 user.txt，调用 input --file user.txt --source 练习输入 --id U1。
2. 保存 rules.json 并运行 plan --rules rules.json。

~~~json
{"rules":[{"rule_id":"R1","rule_rev":1,"content":"编号必须为 P01","source_type":"EXTRACTED","sources":["U1"],"confirm_source":"U1"}]}
~~~

3. 保存 plan.json。command 中 python 应替换为当前可用解释器绝对路径。先用 plan --check plan.json 检查结构，核对用户授权后再 plan --approve plan.json --source 授权出处。

~~~json
{
  "version_id":"V1",
  "goal":"让接手者从文件读取正确编号",
  "non_goals":["不访问业务系统"],
  "items":[{
    "id":"G1","kind":"gate","title":"编号交接","objective":"读取 P01",
    "rules":[["R1",1]],
    "criteria":[{
      "id":"C1","kind":"command","description":"字节必须精确等于 P01",
      "command":["python","-c","from pathlib import Path;print(Path('id.txt').read_bytes());assert Path('id.txt').read_bytes()==b'P01'"],
      "expected":{"bytes":"P01"},"watch":["id.txt"],"rules":[["R1",1]]
    }]
  }],
  "edges":[]
}
~~~

4. 保存 disposition.json，再 input --dispose disposition.json。

~~~json
{"input_id":"U1","disposition_type":"applied","reason":"已确认编号并纳入计划","refs":[{"plan_version":"V1"}]}
~~~

5. 实际写入 id.txt，内容严格为 P01，不加换行。保存 submit.json 为 {"work":"生成编号文件"}，运行 work G1 --submit submit.json，再 work G1 --check。程序保存原始输出与文件指纹。
6. review --task G1 可显示技术通过。review --project 仍需真实人工回执，不能因机器命令通过就宣告项目已经被人工接受。
7. review --compact 只读预览。仅取输出中的 source_digest 和 summaries 写入 summary.json，再 review --compact summary.json。start --query summary 应显示 current，原规则仍能完整读取。

如果将文件写成 P00，强校验应失败。若错误地把校验写成仅检查长度，技术校验可能通过，但模型签字无法代替真实人工确认。修改用户要求、规则或产物后，应按输入处置和版本规则重新审查。
