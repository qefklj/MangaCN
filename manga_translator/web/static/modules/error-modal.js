// 错误分类与提示音
// 依赖 utils.js 的 showToast 与 state（_pauseBeepAudioCtx）。
import { state, showToast } from './utils.js';

// V1.17：错误分类与提示 modal
const ERROR_CLASSIFICATIONS = [
    {
        title: '上下文超限',
        keywords: ['context length', 'token limit', 'context window'],
        suggestion: '请降低设置中的「上下文数」，或减少单次翻译的图片数量。',
    },
    {
        title: '模型下载失败',
        keywords: ['download', 'hf', 'huggingface', 'connectionerror', 'resolve'],
        suggestion: '请检查网络连接，或手动下载模型到 .models/ 目录后重启服务。',
    },
    {
        title: 'Ollama 连接失败',
        keywords: ['connectionrefused', 'ollama', '11434', 'connection refused'],
        suggestion: '请确认 Ollama 服务已启动（命令：ollama serve）。',
    },
    {
        title: '翻译返回空内容',
        keywords: ['empty content', 'done_reason=length', 'empty response'],
        suggestion: '请尝试在模型设置中关闭 thinking 模式，或更换为非 thinking 模型。',
    },
    {
        title: '嵌字路径不存在',
        keywords: ['filenotfounderror', 'no such file', 'no such file or directory'],
        suggestion: '请检查导出目录配置，确保前后缀无多余空格。',
    },
];

export function classifyError(errorDetail) {
    if (!errorDetail) return { title: '任务失败', suggestion: '请查看完整日志排查原因。' };
    const lower = errorDetail.toLowerCase();
    for (const cls of ERROR_CLASSIFICATIONS) {
        if (cls.keywords.some(kw => lower.includes(kw))) {
            return { title: cls.title, suggestion: cls.suggestion };
        }
    }
    return { title: '任务失败', suggestion: '请查看完整日志排查原因。' };
}

export function showErrorModal(errorDetail) {
    const modal = document.getElementById('error-modal');
    if (!modal) return;
    const { title, suggestion } = classifyError(errorDetail);
    document.getElementById('error-modal-title').textContent = title;
    document.getElementById('error-modal-suggestion').textContent = suggestion;
    document.getElementById('error-modal-detail').textContent = errorDetail || '(无详情)';
    modal.style.display = 'flex';
}

export function closeErrorModal() {
    const modal = document.getElementById('error-modal');
    if (modal) modal.style.display = 'none';
}

// V1.16.8：暂停提示音——播放「上下两个音节」(先高后低，类似"叮咚")。
// 使用 Web Audio API 现场合成，无需音频文件依赖。
// 浏览器自动播放策略：AudioContext 必须在用户手势（click/keydown）的同步上下文中
// 创建/resume 才能进入 running 状态。playPauseBeep 在 pollProgress 的 fetch 异步回调中
// 调用，已脱离用户手势上下文，此时 ctx.resume() 会被浏览器拒绝。
// 解决：unlockAudio() 在用户点击「开始」/「校正继续」按钮时同步调用，创建 ctx 并
// 播放一个 0 增益的极短 oscillator（解锁 gesture），让 ctx 进入 running 状态；
// 后续异步调用 playPauseBeep 时 ctx 已是 running，能正常发声。
export function unlockAudio() {
    try {
        if (!state._pauseBeepAudioCtx) {
            const Ctx = window.AudioContext || window.webkitAudioContext;
            if (!Ctx) return;
            state._pauseBeepAudioCtx = new Ctx();
        }
        const ctx = state._pauseBeepAudioCtx;
        if (ctx.state === 'suspended') {
            ctx.resume();
        }
        // 播放一个 0 增益的极短 oscillator 完成解锁手势（无声，仅触发 ctx 进入 running）
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        gain.gain.value = 0;
        osc.connect(gain).connect(ctx.destination);
        osc.start();
        osc.stop(ctx.currentTime + 0.01);
    } catch (err) {
        console.warn('解锁 AudioContext 失败:', err);
    }
}

export function playPauseBeep() {
    try {
        if (!state._pauseBeepAudioCtx) {
            // 兜底：若用户从未点过按钮（如直接打开已暂停项目），此处创建 ctx。
            // 此时 ctx 可能是 suspended 状态，提示音无法播放，但不会报错。
            const Ctx = window.AudioContext || window.webkitAudioContext;
            if (!Ctx) return;
            state._pauseBeepAudioCtx = new Ctx();
        }
        const ctx = state._pauseBeepAudioCtx;
        if (ctx.state === 'suspended') {
            // 异步上下文中 resume 可能被浏览器拒绝，尝试一次无妨
            ctx.resume();
        }
        // ctx 不是 running 时跳过播放（避免静默失败被误判为成功）
        if (ctx.state !== 'running') {
            console.warn('AudioContext 未处于 running 状态，提示音无法播放。请先点击页面按钮解锁。');
            return;
        }

        const now = ctx.currentTime;
        // 第一个音节（上/高）：880Hz，持续 150ms
        const osc1 = ctx.createOscillator();
        const gain1 = ctx.createGain();
        osc1.type = 'sine';
        osc1.frequency.value = 880;
        gain1.gain.setValueAtTime(0, now);
        gain1.gain.linearRampToValueAtTime(0.3, now + 0.01);   // 10ms 起音避免爆音
        gain1.gain.exponentialRampToValueAtTime(0.001, now + 0.15);
        osc1.connect(gain1).connect(ctx.destination);
        osc1.start(now);
        osc1.stop(now + 0.15);

        // 第二个音节（下/低）：660Hz，持续 250ms，间隔 50ms
        const start2 = now + 0.20;
        const osc2 = ctx.createOscillator();
        const gain2 = ctx.createGain();
        osc2.type = 'sine';
        osc2.frequency.value = 660;
        gain2.gain.setValueAtTime(0, start2);
        gain2.gain.linearRampToValueAtTime(0.3, start2 + 0.01);
        gain2.gain.exponentialRampToValueAtTime(0.001, start2 + 0.25);
        osc2.connect(gain2).connect(ctx.destination);
        osc2.start(start2);
        osc2.stop(start2 + 0.25);
    } catch (err) {
        console.warn('播放提示音失败:', err);
    }
}
