# BitEquiv

BitEquiv 判断两个固定位宽的无符号整数表达式在声明的输入范围内是否得到相同结果：Z3 负责证明或证伪，每个反例都由独立的 Python 整数解释器重新计算。

[![CI](https://github.com/gedouluhui/bitequiv/actions/workflows/ci.yml/badge.svg)](https://github.com/gedouluhui/bitequiv/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/tag/gedouluhui/bitequiv?label=release&sort=semver)](https://github.com/gedouluhui/bitequiv/releases)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://github.com/gedouluhui/bitequiv/blob/main/pyproject.toml)
[![License](https://img.shields.io/github/license/gedouluhui/bitequiv)](LICENSE)
[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/gedouluhui/bitequiv/badge)](https://securityscorecards.dev/viewer/?uri=github.com/gedouluhui/bitequiv)

![终端实录](docs/assets/demo.svg)

*`python -m bitequiv check`、`verify-proof` 与 `replay` 的真实输出：Z3 证明受限平均式等价，新求解器重解已保存的 UNSAT 证据，随后一个被故意改动的反例被判为 `mismatch`。原始记录见 [docs/assets/demo.txt](docs/assets/demo.txt)。*

> Alpha：专注位向量工作流，不是 C/LLVM 验证器。求解器证明不是关于生成这些表达式的程序的证明，也不输出可独立检查的证明证书。

## 快速开始

**1. 克隆仓库。**

```bash
git clone https://github.com/gedouluhui/bitequiv.git
cd bitequiv
```

**2. 安装。** 可安装 v0.3.0 Release wheel，或从克隆的源码安装：

```bash
python -m pip install "https://github.com/gedouluhui/bitequiv/releases/download/v0.3.0/bitequiv-0.3.0-py3-none-any.whl"
# 或从克隆目录安装（需要 Python 3.11+）:
python -m pip install .
```

**3. 运行一次会生成报告的检查。** 这个例子会发现反例，并写出 JSON 用例和离线 HTML 解释：

```bash
python -m bitequiv check examples/overflow-mean.json --json result.json --html result.html
```

命令故意返回退出码 **1**，表示发现反例，不是崩溃。双击 `result.html` 即可离线查看：具体输入、发生差异的比特、每一步中间值、输入域以及可复现的 JSON 用例都在其中。已有输出文件不会被覆盖，重复运行请换文件名。

这两个表达式看起来都是求平均：

```text
left:   (x + y) >> 1
right:  (x & y) + ((x ^ y) >> 1)
```

8 位整数中，`x=128, y=128` 时 **left=0、right=128**：左边的加法在右移前已经回绕。把两个输入都限制在 `0..127` 后，两式才在该范围内等价。这是手算示例；求解器可能给出另一个有效反例。

```bash
python -m bitequiv check examples/bounded-mean.json
# 退出 0：在受限范围内等价
python -m bitequiv check examples/shift-distribution.json
# 退出 0：回绕加法对该移位满足分配律
python -m bitequiv check examples/lost-high-bit.json
# 退出 1：左移再右移会丢失高位
```

需要 Python 3.11+ 与 `z3-solver>=4.12,<5`。也会安装 `bitequiv` 命令。源码与 wheel 安装都不需要开发工具；安装依赖可能需要网络，检查与查看报告不需要。

[在线示例](https://gedouluhui.github.io/bitequiv/example-report.html) · [发行版下载](https://github.com/gedouluhui/bitequiv/releases) · [English README](README.md) · [语言契约](docs/DESIGN.md)

## 导出问题，重放证据

0.3.0 新增两个不依赖求解器的命令和可复现基准运行器。请下载最新发行版或从当前源码安装。

```bash
bitequiv export examples/overflow-mean.json --smt2 question.smt2
bitequiv replay docs/example-report.json
```

`export` 不调用求解器，导出包括完整取值范围的标准QF_BV问题。退出0仅代表文件创建成功；将文件交给独立安装的Z3/cvc5后，sat表示可能不等价、unsat表示声明范围内等价、unknown表示未得结论。导出文件不包含求解器专用预算，外部运行需按该求解器说明设置限制。

`replay` 不信任报告写的“通过”，而是从输入重新计算反例：核对指纹、语义、输入域、两个结果、每步数值和二进制、不同bit。完整重算匹配才返回 `verified_counterexample` / 退出0；被篡改为 `mismatch` / 退出1；“等价”或“未知”等不能凭具体反例复验的报告返回 `unverifiable` / 退出2；格式/文件错误退出3。

这两个命令不用Z3也能工作；普通安装仍带Z3以支持`check`。报告复验只能验证其中问题上的具体数学反例，不认证作者、历史求解过程或元数据，更不等于验证所有输入。

### 独立重解 UNSAT 证据

等价报告的 `proof` 保存规范问题哈希、变量声明以及原求解器使用的全部断言（每个变量的两个无符号边界和最终的 `left != right`）。新命令先核对报告、问题指纹、语义、定义域和规范查询，再在全新的 Z3 上下文中重解：

```bash
bitequiv check examples/bounded-mean.json --json equivalence.json
bitequiv verify-proof equivalence.json
# 退出 0：新求解器独立返回 UNSAT
```

修改边界、删除断言、替换问题或查询都会返回 `mismatch` / 退出 1；非等价报告返回 `unverifiable` / 退出 2；缺少 Z3 时明确报告 `Z3 is unavailable` / 退出 2；格式或参数错误退出 3。重解预算由 `--timeout-ms` 和 `--rlimit` 指定。它仍然不是独立证明证书，也不认证历史求解器版本。`replay` 保持无求解器，只复验具体反例。

## 批量语料与 CI 报告

```bash
bitequiv run corpus/ --evidence-dir evidence-run --json summary.json --junit junit.xml --jobs 4
```

按文件名字典顺序处理目录直属的 `*.json`。每个文件可以是普通问题、问题列表，或带稳定 ID 和可选预算的用例包装：

```json
{
  "id": "wrapping-identity",
  "problem": {"width": 8, "variables": ["x"], "left": "x+0", "right": "x"},
  "timeout_ms": 1000,
  "rlimit": 2000000
}
```

`corpus.json` 也可写成 `{"cases": [...]}`。省略 ID 时使用文件名，列表用例追加 `-1`、`-2` 等；显式 ID 必须唯一。用例预算覆盖 `run` 的全局预算。每个用例都在独立 Python 子进程和全新 Z3 上下文中运行，并另有外层进程时限；某个用例崩溃、超时、非法或发现反例都不会阻止后续用例。

证据目录必须是不存在的新目录且位于语料目录之外。每个用例目录保存规范 `problem.json`、可移植 `query.smt2` 和完整 `report.json`；非法用例只有说明原因的 `report.json`。具体反例用 `replay` 复验，等价结果用 `verify-proof` 重解。已有输出不会覆盖。

JSON 汇总包含固定顺序的结果、源文件 SHA-256、有效预算、计数和相对证据路径，不含时间戳、耗时或绝对路径。同一语料、求解器版本和预算会生成相同汇总字节。JUnit 中等价为通过，反例/非法为失败，未知为错误。批量退出码取最高严重度：0＝全部等价（或空语料），1＝有反例但无更差结果，2＝有未知但无非法用例，3＝有非法用例或语料/输出错误。

`--jobs N` 默认值为 **1**，允许 **1–64**。同时求解的进程数不超过 `min(N, 用例数)`；每个用例仍有独立 Python 子进程、全新 Z3 上下文、有效用例预算和外层时限。只有求解阶段并发，结果按原词法顺序收集，证据、汇总和 JUnit 写入始终串行且使用排他创建。因此同一语料和求解器下，1 与 N 个 job 生成字节相同的排序汇总与 JUnit，混合崩溃、超时、非法和反例时也如此。崩溃仍记为 `unknown`，严重度与不覆盖规则不变。

## 可复现的 SAT/UNSAT/unknown 基准

已发布语料包含 15 个固定用例，覆盖位宽 1、4、8、16、32、64，0–8 个变量，以及常量、恒等、回绕、平均、移位、乘法、按位和算术形状。`different` 对应 SAT，`equivalent` 对应 UNSAT，另有两个刻意限制资源的 `unknown` 用例。

```bash
python scripts/generate_benchmark_corpus.py --check
python -m bitequiv benchmark benchmarks/corpus.json --repeat 5 --output artifacts/benchmark-local
```

基准串行运行，避免并发干扰计时。每次重复都启动新进程；语料条目可覆盖全局 `--timeout-ms`/`--rlimit` 默认值。`startup_ms` 从进程启动计到 ready 信号（含 Python 与 Z3 导入），`solve_ms` 只计 `check()`（查询构造、求解与具体重放），`total_ms` 从进程启动计到退出。新输出目录在 `raw.jsonl` 保留全部原始样本，在 `metadata.json` 记录环境、求解器和语料身份，并在 `summary.json` 给出每个用例的中位数、最小值、均值、p90、最大值和排序样本。硬件、Z3 绑定/原生库及语料 SHA-256 哈希便于审计；耗时不是可跨机器比较的性能保证。退出 **0** 表示所有观测状态符合预期，**1** 表示不匹配或 worker 失败，**3** 表示输入、参数或输出 I/O 非法。已有基准输出目录不会覆盖。

`check`、`export`、`replay`、`verify-proof` 均支持用 `-` 从有大小限制的标准输入读取；问题上限 64 KiB，报告/证明上限 1 MiB。`bitequiv --version` 无需子命令或求解器即可显示版本。

## 为什么需要它

它要防的失败很具体：一个改写看起来代数上成立，所有输入恰好很小的测试都能通过，却只在没人试过的输入上按声明位宽回绕。`(x + y) >> 1` 和 `(x & y) + ((x ^ y) >> 1)` 看起来都是平均；8 位下 `x=128, y=128` 时前者的加法在右移前回绕，结果为 0。用 `x=3, y=5` 的单元测试永远看不到这一点。

困难的推理由 Z3 完成。BitEquiv 补上小型声明式输入格式、严格语言边界、独立反例重放、CI 退出语义和可离线阅读的证据，让一个小型字级改写可以被解释和回归测试，而不是靠争论。它不是编译器验证器，也不声称新算法。

报告包含规范输入 SHA-256、求解器版本、预算和确切定义域。等价结果还保存求解器的全部断言与声明，供新上下文重解 UNSAT。哈希标识规范化输入，不是签名或证明证书；等价结论仍信任 Z3 与我们的翻译。具体解释器共享解析器，但不共享符号算子实现；独立不等于独立开发或形式化验证。

## 必须读懂的边界

- 位宽为 1–64，最多 8 个变量。每一步都按该位宽回绕；不是 Python 任意精度整数，也不是 C 的整数提升规则。
- `>>` 是逻辑右移；移位量也是同宽位向量，值大于等于位宽时结果为 0。这不是 C 越界移位规则。
- 支持 `+ - * & | ^ << >>`、一元 `+ - ~` 与括号，不支持函数、导入、除法、比较、浮点或任意代码执行。
- 只允许非空、无符号、包含两端的变量范围。超时／资源不足返回未知，绝不等同于通过。
- 输出包括表达式与反例值；私有代码的报告不要直接公开。

退出码：0＝在声明范围内等价；1＝找到并重放反例；2＝未知；3＝输入、参数或文件操作出错。

## 验证与贡献

```bash
python -m unittest discover -s tests -v
python scripts/check_docs.py
python scripts/generate_benchmark_corpus.py --check
python -m bitequiv benchmark benchmarks/corpus.json --repeat 1 --output artifacts/benchmark-smoke
python scripts/check_mutations.py
python -m pip install ".[crosscheck]"
python scripts/check_cross_solver.py
```

测试覆盖手算边界、小位宽逐算子穷举、求解结论与枚举对照、反例重放分歧、真实 CLI 与文件保护。变异测试只改临时副本，不修改产品源码。报告没有独立证明证书；等价结论仍信任 Z3 和表达式转换。

跨求解器检查把独立导出的SMT问题交给Z3和cvc5，与原Z3 API路径比较，并重放SAT赋值。缺少cvc5、超时、unknown和不一致均使该检查失败，不能当作跳过后通过；有限语料上的一致仍不是独立证明证书。

请提交可公开的最小反例及位宽、输入范围，不提交账号、私有源码或数据。详细语义见 [DESIGN.md](docs/DESIGN.md)，英文使用说明见 [README.md](README.md)。MIT 许可；项目由 AI 辅助实现。

## 状态与支持

版本 0.3.0 是面向 Python 3.11+ 和 `z3-solver>=4.12,<5` 的 alpha。安装通过 GitHub Release 与本源码树提供，没有 PyPI 发布。维护为尽力而为，不提供 SLA。

语言是 1-64 位单一无符号宽度，具有显式算子和范围；不是 C/LLVM 语义。不提供自动 LLVM 提取、最小 witness 保证、常量时间/安全声明或独立可检查的证明证书。
