# FFT处理进程
import multiprocessing
import sys
import traceback
import numpy as np
from scipy.interpolate import CubicSpline


# 数据无关的中间量缓存：key 完全由配置决定
_fft_setup_cache = {}


def run_fft_process(
        fft_in_left_queue,
        left_volume_value,
        right_volume_value,
):
    """启动FFT处理进程"""
    fft_process_left = multiprocessing.Process(
        target=fft_process_loop,
        name="FFT 左",
        args=(
            fft_in_left_queue,
            left_volume_value,
            right_volume_value,
        ),
    )

    fft_process_left.start()
    return fft_process_left


def fft_process_loop(
        fft_in_queue,
        left_volume_value,
        right_volume_value,
):
    """FFT处理进程"""
    while True:
        event = fft_in_queue.get()
        try:
            if event is None:
                break
            data, event = event
            # 新增音量计算代码（在FFT处理前）
            max_amplitude = 32767.0  # 16bit有符号整型最大值
            left_rms = np.sqrt(np.mean(data[0] ** 2))
            left_percent = left_rms / max_amplitude * 143.88

            right_rms = np.sqrt(np.mean(data[1] ** 2))
            right_percent = right_rms / max_amplitude * 143.88

            # 执行FFT
            left_fft = fft(data[0], **event)
            right_fft = fft(data[1], **event)
            # 合并左右频谱
            middle_fft = np.maximum(left_fft, right_fft)

            # 进行FFT后处理，并将结果放入显示队列
            update_fft_data(
                middle_fft,
                left_percent,
                right_percent,
                left_volume_value,
                right_volume_value,
                **event
            )
        except Exception as e:
            traceback.print_exc()
        finally:
            fft_in_queue.task_done()

    print('quit_process_fft-------------------')


def _get_fft_setup(data_len, window_beta, target_rate, target_freqs, use_max_num):
    """
    获取（或构建）数据无关的中间量。这些量只依赖配置，不依赖音频数据。
    """
    key = (
        data_len,
        window_beta,
        target_rate,
        target_freqs.tobytes(),
        use_max_num,
    )
    cached = _fft_setup_cache.get(key)
    if cached is not None:
        return cached

    # 时域加窗
    window = np.kaiser(data_len, window_beta)
    compensation = 1.0 / np.mean(window)

    # 频率轴
    a = np.fft.fftfreq(data_len, 1 / target_rate)
    pos_mask = a >= 0
    pos_freqs = a[pos_mask]

    # 对数频率仓边界（与原逻辑一致）
    log_freqs = np.log(target_freqs + 1e-10)
    freq_bins = np.exp(np.convolve(log_freqs, [0.5, 0.5], mode='valid'))
    freq_bins = np.insert(freq_bins, 0, 0)
    freq_bins = np.append(freq_bins, np.inf)
    lefts, rights = freq_bins[:-1], freq_bins[1:]

    start_idx = np.searchsorted(pos_freqs, lefts, side='left')
    end_idx = np.searchsorted(pos_freqs, rights, side='left')
    n_in_band = end_idx - start_idx

    # 复现原循环里"use_max 一旦为 True 就不再回退"的粘性行为。
    # 原条件：走 spline 需要 not use_max and (n_in_band <= use_max_num or i == 0)。
    # 因此第一个走 max 的索引 = 第一个 i != 0 且 n_in_band[i] > use_max_num 的位置。
    trigger = n_in_band > use_max_num
    trigger[0] = False  # i == 0 永远走 spline
    use_max_arr = np.maximum.accumulate(trigger)
    if use_max_arr.any():
        first_max_idx = int(np.argmax(use_max_arr))
    else:
        first_max_idx = len(target_freqs)

    setup = {
        'window': window,
        'compensation': compensation,
        'pos_mask': pos_mask,
        'pos_freqs': pos_freqs,
        'start_idx': start_idx,
        'end_idx': end_idx,
        'first_max_idx': first_max_idx,
        'n_total': len(target_freqs),
        # reduceat 要求参与归约的频带都非空；否则回退循环
        'max_bands_nonempty': bool(np.all(n_in_band[first_max_idx:] > 0)),
    }
    _fft_setup_cache[key] = setup
    return setup


def fft(
        data,
        target_freqs,
        window_beta,
        target_rate,
        use_max_num,
        *args, **kwargs
):
    """向量化改进版FFT能量密度计算（与原逻辑等价）"""
    target_freqs = np.asarray(target_freqs, dtype=np.float64)
    s = _get_fft_setup(
        len(data), window_beta, target_rate, target_freqs, use_max_num
    )

    # 加窗 + FFT
    fft_data = np.fft.fft(data * s['window'] * s['compensation'])
    pos_mag = np.abs(fft_data[s['pos_mask']]) / len(data) * 2

    target_energy = np.empty(s['n_total'])
    first_max = s['first_max_idx']

    # 第一段：样条插值。一次 cs(array) 调用代替逐点的 cs(scalar)
    if first_max > 0:
        cs = CubicSpline(s['pos_freqs'], pos_mag, bc_type='not-a-knot')
        target_energy[:first_max] = cs(target_freqs[:first_max])

    # 第二段：频带内取 max
    if first_max < s['n_total']:
        starts = s['start_idx'][first_max:]
        ends = s['end_idx'][first_max:]
        if s['max_bands_nonempty']:
            # 频带连续：ends[i] == starts[i+1]，所以 reduceat 用 starts 作段起点即可
            sub = pos_mag[starts[0]:ends[-1]]
            rel_starts = starts - starts[0]
            target_energy[first_max:] = np.maximum.reduceat(sub, rel_starts)
        else:
            # 有空频带时回退循环，保持与原逻辑一致
            for j, i in enumerate(range(first_max, s['n_total'])):
                target_energy[i] = np.max(pos_mag[starts[j]:ends[j]])

    return target_energy


middle_fft_data_list = []  # 用于存放滑动窗口的FFT数据
left_volume_history = []
right_volume_history = []


def update_fft_data(
    middle_fft,
    left_percent,
    right_percent,
    left_volume_value,
    right_volume_value,
    target_freqs,
    window_beta,
    target_rate,
    use_max_num,
    fft_window_size,
    alpha,
    max_alpha,
    data_pipe,
):
    global middle_fft_data_list
    global left_volume_history, right_volume_history

    def process_smoothing(history_list, new_value, window_size, alpha, axis=None):
        """统一处理滑动窗口维护和平滑值计算"""
        history_list.append(new_value)
        if len(history_list) > window_size:
            history_list = history_list[-window_size:]
        weights = alpha ** np.arange(len(history_list))[::-1]
        smoothed = np.average(history_list, axis=axis, weights=weights)
        return history_list, smoothed

    # ==== 音量处理 ====
    left_volume_history, smooth_left = process_smoothing(
        left_volume_history, left_percent, fft_window_size, alpha
    )
    right_volume_history, smooth_right = process_smoothing(
        right_volume_history, right_percent, fft_window_size, alpha
    )

    left_volume_value.value = max(smooth_left, left_percent * max_alpha)
    right_volume_value.value = max(smooth_right, right_percent * max_alpha)

    # ==== FFT数据处理 ====
    middle_fft_data_list, a_middle = process_smoothing(
        middle_fft_data_list, middle_fft, fft_window_size, alpha, axis=0
    )

    current_data = middle_fft_data_list[-1]
    magnitude_array = 20 * np.log10(a_middle + 1e-10)
    data_array = 20 * max_alpha * np.log10(np.maximum(current_data, 0) + 1e-10)
    magnitudes = np.maximum(magnitude_array, data_array)
    data_pipe.send(magnitudes)
    data_pipe.recv()