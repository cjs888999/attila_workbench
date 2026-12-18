# Three.js vendor

用于模型对象的部件级 3D 预览。来源：npm `three@0.128.0`。

包含文件：

- `three.min.js`：Three.js r128 主库
- `GLTFLoader.js`：r128 的经典脚本版 glTF 加载器
- `OrbitControls.js`：r128 的经典脚本版相机控制器
- `LICENSE`：MIT 许可证

这些文件只供工作台本地离线使用，不参与游戏数据。RPFM 导出的 glTF 由工作台后端先把 DDS 纹理转换为 PNG，再由本目录的 Three.js 渲染。
