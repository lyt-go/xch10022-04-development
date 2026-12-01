# 考古发掘资料管理系统

考古学家、发掘技师和文物修复师共同管理考古发掘探方，记录出土遗物遗存，鉴定修复后按发掘规程编制报告归档。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 遗址登记 | `site_register` | 遗址档案 | 遗址编号、遗址名称、所属年代 |
| 探方布设 | `trench_layout` | 探方档案 | 探方编号、所属遗址、边长尺寸 |
| 地层记录 | `stratum_record` | 地层档案 | 所属探方、层位编号、土层描述 |
| 遗物登记 | `artifact_register` | 遗物档案 | 遗物编号、出土地点、出土层位 |
| 遗迹记录 | `feature_record` | 遗迹档案 | 遗迹编号、所属探方、遗迹类型 |
| 遗迹先后关系 | `feature_relation` | 先后关系 | 关系编号、所属探方、前序/后序遗迹 |
| 局部暂扣 | `locality_hold` | 暂扣登记 | 所属探方、暂扣原因、待补材料 |
| 摄影记录 | `photography_log` | 照片档案 | 拍摄对象、拍摄类型、拍摄角度 |
| 绘图档案 | `drawing_archive` | 绘图记录 | 绘图编号、绘图对象、绘图类型 |
| 土样采集 | `soil_sample_tag` | 土样档案 | 样品编号、取样探方、取样层位 |
| 测年鉴定 | `dating_test` | 测年记录 | 送检样品、测年方法、测年结果 |
| 文物修复 | `restoration_record` | 修复档案 | 修复对象、病害类型、修复方法 |
| 保存环境 | `conservation_env` | 环境记录 | 保存空间、温度读数、湿度读数 |
| 陶器类型学 | `ceramic_typology` | 类型记录 | 器物编号、器型类型、纹饰描述 |
| 发掘日志 | `daily_journal` | 日志档案 | 发掘日期、所属探方、工作内容 |
| 测绘记录 | `survey_mapping` | 测绘数据 | 测绘对象、测绘方法、控制点数量 |
| 田野报告 | `field_report` | 报告档案 | 报告编号、所属遗址、报告章节 |
| 学术论文 | `academic_paper` | 论文档案 | 论文标题、研究遗址、作者团队 |
| 合作团队 | `cooperation_team` | 团队档案 | 团队名称、所属机构、参与人员 |
| 公众传播 | `public_outreach` | 传播资料 | 资料名称、传播主题、目标受众 |

## 遗迹先后与地层复核

- 遗迹身份 = `所属探方 + 遗迹编号`。H17 的 A 与 H18 的 A 是两处遗迹，重名不会被自动串联。
- 打破关系按「较晚 打破 较早」登记，例如 `A 打破 B`；只有同探方、已核验的关系参与相对先后判断。
- 新增关系若使生效顺序成环，不会被写进生效顺序，而是登记为 `顺序冲突` 证据；
  已签发的地层顺序凭据不会因为一次失败提交而被覆盖或作废。
- 地层记录 `提交复核` 必须关联一张相对顺序凭据。凭据可按
  `所属探方 + 前序遗迹 + 后序遗迹` 领取，同一端点会复用已签发凭据；也可以直接引用 `CRED-xxxx`。
- 签收后凭据编号、依据关系、签收时间都留在记录上，可随时回查此刻是否仍可采用。
- `locality_hold` 暂扣某探方时：新增关系与新签发凭据被拒绝，
  但已签发凭据、历史签收仍可回查，并给出「场地还缺什么」的待补材料。

相关接口：

```text
GET  /api/feature_relation/order?trench=H17       探方顺序、已核验关系、未解决证据
GET  /api/stratum_record/order?trench=H17         同上（供地层复核引用）
GET  /api/locality_hold/order?trench=H17          同上（暂扣期间回查）
POST /api/feature_relation/credentials            领取/复用相对顺序凭据
GET  /api/feature_relation/credentials            凭据台账（含已失效）
GET  /api/feature_relation/credentials/{编号}     回查凭据是否仍可采用
GET  /api/stratum_record/{id}/receipt             回查一份地层的签收凭据
GET  /api/feature_record/{id}/relations           单处遗迹的先后关系视图
```

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
