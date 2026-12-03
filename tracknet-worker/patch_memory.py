"""Apply a sequential, chunked-median patch to upstream TrackNetV3.

Only concat background mode is changed. Other modes retain the upstream
implementation. The patch fails closed if the expected upstream method changes.
"""
from pathlib import Path
import sys

path = Path(sys.argv[1])
source = path.read_text(encoding="utf-8")

original_def = "    def __gen_median__(self, max_sample_num, video_range):"

if "def __gen_median_original__(" in source and "V3R2_SEQUENTIAL_CHUNKED_MEDIAN" in source:
    print(f"Already patched: {path}")
    raise SystemExit(0)

if source.count(original_def) != 1:
    raise SystemExit(
        "Expected exactly one upstream __gen_median__ method; "
        "source was not modified."
    )

replacement = '''    def __gen_median__(self, max_sample_num, video_range):
        """Generate concat background using sequential sampling and chunked median."""
        if self.bg_mode != "concat":
            return self.__gen_median_original__(max_sample_num, video_range)

        print('Generate median image... [V3R2_SEQUENTIAL_CHUNKED_MEDIAN]', flush=True)
        if video_range is None:
            start_frame, end_frame = 0, self.video_len
        else:
            start_frame = max(0, int(video_range[0] * self.fps))
            end_frame = min(int(video_range[1] * self.fps), self.video_len)

        video_seg_len = max(0, end_frame - start_frame)
        if video_seg_len == 0:
            raise RuntimeError("Video range contains no frames for median background")

        sample_step = (
            max(1, video_seg_len // max_sample_num)
            if video_seg_len > max_sample_num
            else 1
        )

        # Seek only once, then decode sequentially. Repeated CAP_PROP_POS_FRAMES
        # seeks on long-GOP MP4 files can repeatedly decode intervening frames.
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
        frame_list = []
        sampled = 0
        frame_id = start_frame

        while frame_id < end_frame:
            success, frame = self.cap.read()
            if not success:
                break

            if (frame_id - start_frame) % sample_step == 0:
                rgb = frame[..., ::-1]
                resized = Image.fromarray(rgb).resize((self.WIDTH, self.HEIGHT))
                frame_list.append(np.asarray(resized, dtype=np.uint8))
                sampled += 1

                if sampled % 300 == 0:
                    rss_mb = "unknown"
                    try:
                        with open("/proc/self/status", "r", encoding="utf-8") as status:
                            for line in status:
                                if line.startswith("VmRSS:"):
                                    rss_mb = f"{int(line.split()[1]) / 1024:.0f} MiB"
                                    break
                    except OSError:
                        pass
                    print(
                        f"Median sampling progress: {sampled} frames; "
                        f"video frame {frame_id}/{end_frame}; RSS {rss_mb}",
                        flush=True,
                    )

            frame_id += 1

        if not frame_list:
            raise RuntimeError("Unable to sample frames for median background")

        # Compute exact per-pixel median in small row bands. This avoids
        # stacking all 1800 resized frames into a second full-size array.
        median_rgb = np.empty((self.HEIGHT, self.WIDTH, 3), dtype=np.uint8)
        row_chunk = 16
        for row_start in range(0, self.HEIGHT, row_chunk):
            row_end = min(row_start + row_chunk, self.HEIGHT)
            chunk = np.stack(
                [sample[row_start:row_end] for sample in frame_list],
                axis=0,
            )
            median_rgb[row_start:row_end] = np.median(
                chunk, axis=0
            ).astype(np.uint8)
            del chunk
            print(
                f"Median calculation progress: rows {row_end}/{self.HEIGHT}",
                flush=True,
            )

        median = np.moveaxis(median_rgb, -1, 0)
        print(
            f"Median image generated. Samples: {sampled}; "
            f"shape: {median.shape}",
            flush=True,
        )
        return median

    def __gen_median_original__(self, max_sample_num, video_range):'''

source = source.replace(original_def, replacement, 1)
path.write_text(source, encoding="utf-8")
print(f"Patched {path}: sequential sampling and chunked median for concat mode only")
