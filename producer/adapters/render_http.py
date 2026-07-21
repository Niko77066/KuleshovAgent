"""渲染机 HTTP adapter（默认渲染通路，2026-07-20 双跑验收切默认）。

母仓实现：tools/render-remote.sh；知识包：produce/references/server-render.md；
API 契约：docs/render-http-api.md。本 stub 固化不可失传的硬契约：

端点与认证
- POST $RENDER_URL（具体端点在母仓 tools/render-remote.sh / 飞书环境变量表，公开仓不落 IP）
- Authorization: Bearer $FFMPEG_RENDER_HTTP_TOKEN（.env；2026-07-21 活体验证：
  真 token 空负载→400、假 token→401——认证层探针写法，别用整片渲染试凭据）
- 出口 IP 必须 = $RENDER_EGRESS_IP（VPN 指定节点，安全组只放行该源）——开工预检查

请求与响应
- 负载 {"hyperframesVersion": "0.7.3|0.7.57|0.7.60 实测均可", "projectTar": {"url": <tar CDN url>},
  "quality": "high"}；素材必须走 CDN URL（本地相对路径进 tar 会 404）
- 200 + video/mp4 = 成功（X-Render-Duration-Ms 头有服务端耗时）；
  503 = 并发闸满退避重试；422 = composition 业务失败看 logTail
- 实测比本地 docker 快 ~2.3×（65.7s 真片服务端 129s 渲完）

工艺硬规
- compose 一律自带 woff2 字体、禁 local() 系统字体（Linux font-kit 兜底会换行漂移，
  真片双跑 SSIM 0.981 的根因）；font-weight 只取 woff2 实有档
- 本地 hyperframes render --docker 为兜底通路；切换执行环境 = 复现性降级，
  走合同违约流程（不许"同版本所以不算降级"的语义缩窄——Codex 空调片反面教材）
"""

# 具体端点/出口 IP 属运维信息，从母仓 .env / render-remote.sh 读取，公开仓不硬编码
ENV_RENDER_URL = "RENDER_URL"
ENV_EGRESS_IP = "RENDER_EGRESS_IP"
ENV_TOKEN = "FFMPEG_RENDER_HTTP_TOKEN"
MOTHER_SCRIPT = "~/kuleshov/tools/render-remote.sh"
