# BitEquiv：把整数优化变成可检查的命题

[直接查看在线示例](https://gedouluhui.github.io/bitequiv/example-report.html) · [发行版下载](https://github.com/gedouluhui/bitequiv/releases)

比较两个固定位宽的无符号整数表达式。Z3 负责求解；独立的 Python 整数解释器重放反例；离线 HTML 报告展示具体输入、逐步结果与发生差异的比特。

不是新求解器，也不替代完整 C / LLVM 程序验证。它适合讲解、检查和回归测试小型位运算改写，不证明性能、常数时间或模型质量。

## 快速开始

需要 Python 3.11+。可直接安装 v0.3.0 Release wheel,或在源码目录创建并激活虚拟环境：

```bash
python -m pip install "https://github.com/gedouluhui/bitequiv/releases/download/v0.3.0/bitequiv-0.3.0-py3-none-any.whl"
# 或从源码安装:
python -m pip install .
python -m bitequiv check examples/overflow-mean.json --json result.json --html result.html
```

这条示例命令应返回退出码 **1**，表示发现反例，不是工具崩溃。双击 `result.html` 即可查看，不需要网络。再次运行请换输出文件名，已有文件不会被覆盖。目前不宣称已发布到 PyPI。

8 位整数中，`(x+y)>>1` 与 `(x&y)+((x^y)>>1)` 看似都是求平均，但 x=y=128 时前者先溢出，得到 0，后者得到 128。限制 x、y 都不超过 127 后，两式才在该范围内等价。工具给出的具体反例不保证是最小反例，也可能与这个手算例子不同。

```bash
python -m bitequiv check examples/bounded-mean.json
python -m bitequiv check examples/lost-high-bit.json
```

## 0.2 源码的新证据工作流

0.2.1新增两个不依赖求解器的命令；0.1.0发行资产保持不变，请下载最新发行版或从当前源码安装。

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

## 快速开始与支持状态

### 问题
为两个小型固定宽度无符号整数表达式的等价性寻找具体反例，并独立重放证据。

### 安装
```sh
python -m pip install .
```

### 成功命令
```sh
python -m bitequiv check examples/bounded-mean.json
```
预期：Z3 在受限非空域上证明表达式等价；退出码 0。

### 故意失败命令
```sh
python -m bitequiv check examples/overflow-mean.json --json result.json --html result.html
```
预期：找到满足赋值并独立重放，命令退出码 1。

### 证据与覆盖边界
证据包括手算回绕/移位用例、宽度 1-4 的穷举算子表、小型域求解器/枚举器对比、真实资源限制 unknown、witness 不一致对照、子进程往返、可选跨求解器检查和报告重放。求解器证明不是关于生成表达式的程序的证明，也不输出证明证书。

### 支持状态
版本 0.3.0 是面向 Python 3.11+ 和 z3-solver>=4.12,<5 的 alpha。文档通过 GitHub Release 提供源码和 wheel 安装，不是 PyPI。维护为尽力而为，不提供 SLA。

### 限制
语言是 1-64 位单一无符号宽度，具有显式算子和范围；不是 C/LLVM 语义。不提供自动 LLVM 提取、最小 witness 保证、常量时间/安全声明或独立可检查的证明证书。
