// 控制台与登录台共用同一主题，当前标签页的选择优先于本地偏好。
// 两个存储区可能单独禁用，任一失败都不影响另一个和当前页面。
import { ref } from "vue";

const key = "xjy.dark";
function preference(area, value) {
  try {
    if (value === undefined) return window[area].getItem(key);
    window[area].setItem(key, value);
  } catch { /* 隐私模式只保留内存状态 */ }
}
export const dark = ref((preference("sessionStorage") ?? preference("localStorage")) === "1");
function paint() {
  document.documentElement.classList.toggle("darkmode", dark.value);
  document.querySelector('meta[name="theme-color"]').content = dark.value ? "#0B1019" : "#F7F6F2";
}
paint();
export function toggleTheme() {
  dark.value = !dark.value;
  paint();
  for (const area of ["sessionStorage", "localStorage"]) preference(area, dark.value ? "1" : "0");
}
