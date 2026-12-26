// Vite 资产导入的环境声明。必须放在无 import/export 的纯 .d.ts 里：
// global.d.ts 带 export {} 是模块文件，通配 declare module 在里面不生效（TS2307）。
declare module '*.png' {
  const src: string;
  export default src;
}

// Vite worker 导入（Monaco 的 editor/json/css/html/ts worker 走 ?worker 打包）
declare module '*?worker' {
  const WorkerFactory: new () => Worker;
  export default WorkerFactory;
}
