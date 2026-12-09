# Frontend

React、TypeScript 与 Vite 实现的 KB 口播 Web 前端。

## Mobile Web

响应式移动工作台与桌面 Web 共用域名、账号和 API。视口宽度低于
`1024px` 时默认进入移动界面；灰度期间可通过以下变量关闭：

```env
VITE_MOBILE_UI_ENABLED=false
```

桌面宽度继续使用现有工作台。移动页面和 8 步创作编辑器均按路由懒加载，
不会把完整桌面编辑器放入移动端首屏。

## Development

```sh
npm install
npm run dev
```

## Verification

```sh
npm run type-check
npm run test:unit
npm run build
```
