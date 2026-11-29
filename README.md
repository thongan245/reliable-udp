# Truyền tệp tin cậy trên UDP

Ứng dụng dòng lệnh Python truyền một tệp qua UDP/IPv4. Bên gửi chọn Go-Back-N hoặc Selective Repeat. Mỗi đầu có thể giả lập mất gói và độ trễ cho các datagram đi ra. Bên nhận kiểm tra CRC32 từng datagram, SHA-256 của toàn bộ nội dung và chỉ công bố tệp khi nhận đủ dữ liệu hợp lệ.

## Chạy trên hai máy

Cần Python 3.10 trở lên và thư mục đầu ra nằm trên hệ thống tệp hỗ trợ hard link, chẳng hạn ext4 hoặc NTFS. Dùng `python` hoặc `py -3` nếu hệ thống đặt tên lệnh Python như vậy. Chạy từ thư mục vừa giải nén.

**Máy nhận** lắng nghe trên UDP 9000. Dùng địa chỉ IPv4 của máy nhận trên LAN và cho phép lưu lượng đến cổng này nếu có tường lửa.

```bash
python3 udpfile.py receive --port 9000 --output received --loss 15 --max-delay-ms 30 --seed 202
```

**Máy gửi** thay `192.168.1.20` bằng IPv4 của máy nhận. Nếu đang thử với hai cửa sổ terminal trên cùng máy, dùng `127.0.0.1`.

```bash
python3 udpfile.py send 192.168.1.20 du-lieu.bin --port 9000 --mode sr --window 32 --timeout-ms 200 --loss 15 --max-delay-ms 30 --seed 101
```

Mở lại máy nhận cho mỗi lượt. Đổi `--mode sr` thành `--mode gbn` để so sánh. Mỗi lượt cần tên tệp đích mới, thư mục đầu ra khác hoặc di chuyển bản nhận của lượt trước. Bên nhận báo lỗi nếu đích đã tồn tại.

| Tuỳ chọn | Ý nghĩa |
| --- | --- |
| `--loss 15` ở máy gửi | Mỗi datagram đi từ máy gửi có 15% xác suất rơi, kể cả DATA và gói điều khiển. |
| `--loss 15` ở máy nhận | Mỗi datagram đi từ máy nhận có 15% xác suất rơi, kể cả ACK. Có thể cấu hình hai hướng độc lập. |
| `--min-delay-ms`, `--max-delay-ms` | Mỗi datagram còn lại nhận một độ trễ ngẫu nhiên trong khoảng đã chọn. Độ trễ khác nhau có thể đảo thứ tự đến. Mặc định cả hai là 0. |
| `--seed` | Cố định chuỗi ngẫu nhiên của từng đầu. Thời điểm xử lý và số lần gửi lại vẫn phụ thuộc vào lịch chạy của hệ điều hành. |
| `--window` | Số thứ tự tối đa nằm trong cửa sổ gửi, từ 1 đến 512. Mặc định 32. |
| `--timeout-ms`, `--retries` | Thời gian chờ ACK và số lần gửi lại tối đa cho mỗi gói. Mặc định 200 ms và 30 lần. Khi thử, đặt timeout cao hơn tổng độ trễ dự kiến hai chiều cộng thời gian xử lý. |
| `--wait-seconds`, `--idle-seconds` | Giới hạn chờ START và thời gian im lặng của phiên tại máy nhận. Mặc định chờ START vô hạn. Timeout phiên dùng giá trị lớn hơn giữa 15 giây (có thể đổi bằng `--idle-seconds`) và toàn bộ khoảng thử lại của máy gửi. |

Trạng thái thành công in JSON chứa SHA-256, số byte, thời gian, thông lượng hữu ích (MiB/s), số gói thử gửi, số gói bị giả lập bỏ, số gói lỗi định dạng hoặc CRC32 và số lần truyền lại ở bên gửi. Có thể kiểm tra trực tiếp tệp đầu ra bằng `sha256sum received/du-lieu.bin` trên Linux hoặc `Get-FileHash received/du-lieu.bin -Algorithm SHA256` trên PowerShell. Khi lỗi, chương trình trả mã thoát 1 và thông báo trên stderr.

## Đặc tả datagram

Header cố định 27 byte, thứ tự byte mạng (big-endian), nối tiếp bởi tối đa 1.200 byte payload. Một DATA đầy đủ có 1.227 byte ở tầng UDP payload.

| Vị trí byte | Trường | Kích thước | Giá trị |
| --- | --- | --- | --- |
| 0–3 | Magic | 4 B | ASCII `RUF1` |
| 4 | Flags | 1 B | START=1, START_ACK=2, DATA=4, ACK=8, FIN=16, FIN_ACK=32, ERROR=64. Mỗi gói mang một giá trị. |
| 5–12 | Transfer ID | 8 B | Số ngẫu nhiên nhận diện phiên, đi cùng địa chỉ và cổng của đối tác. |
| 13–16 | SeqNum | 4 B | DATA bắt đầu từ 0. FIN dùng tổng số gói DATA. START dùng 0. |
| 17–20 | AckNum | 4 B | START_ACK và FIN_ACK xác nhận SeqNum tương ứng. ACK trong Go-Back-N mang SeqNum tiếp theo đang chờ. ACK trong Selective Repeat mang SeqNum vừa xác nhận. |
| 21–22 | Payload Length | 2 B | Độ dài payload thực tế. |
| 23–26 | Checksum | 4 B | CRC32 trên header với trường Checksum đặt bằng 0, sau đó đến payload. |

START mang JSON UTF-8 với `name`, `size`, `mode`, `window`, `timeout_ms` và `retries`. FIN mang 32 byte SHA-256 ở dạng nhị phân. ACK, START_ACK và FIN_ACK có payload rỗng. ERROR mang thông báo UTF-8. Các trường số thứ tự hoặc xác nhận chưa dùng đặt bằng 0.

```mermaid
sequenceDiagram
    participant S as Máy gửi
    participant R as Máy nhận
    S->>R: START (tên, kích thước, chế độ, cửa sổ)
    R-->>S: START_ACK
    loop Còn dữ liệu
        S->>R: DATA (SeqNum, CRC32)
        R-->>S: ACK (AckNum)
    end
    S->>R: FIN (SHA-256)
    Note over R: Đối chiếu SHA-256 và công bố tệp
    R-->>S: FIN_ACK
```

### Cửa sổ và phục hồi

- **Go-Back-N.** Máy nhận chỉ ghi gói đúng thứ tự và gửi ACK tích luỹ cho vị trí kế tiếp. Máy gửi chạy bộ đếm thời gian cho đầu cửa sổ. Khi hết thời gian, nó gửi lại toàn bộ các gói đang chờ ACK.
- **Selective Repeat.** Máy nhận giữ các gói đến sớm trong cửa sổ và ACK riêng từng gói. Khi lấp được khoảng trống, nó ghi liên tiếp các gói đã đủ thứ tự. Máy gửi theo dõi deadline của từng gói và chỉ gửi lại gói hết hạn.
- **Mở và đóng phiên.** START và FIN có timeout và cơ chế gửi lại riêng. Máy nhận ACK lại khi gặp START trùng hoặc FIN trùng. Sau khi lưu tệp, máy nhận giữ phiên trong khoảng thời gian gửi lại của máy gửi rồi mới in kết quả cuối và thoát. Số giây trong JSON phía nhận chỉ tính đến lúc gửi FIN_ACK lần đầu.
- **Tính toàn vẹn.** Tệp tạm được ghi theo thứ tự và dọn khi phiên thất bại. Sau khi so SHA-256 khớp, máy nhận tạo liên kết tới tệp tạm tại đường dẫn đích bằng thao tác nguyên tử không ghi đè. Máy gửi chỉ báo thành công khi nhận FIN_ACK. Nếu toàn bộ FIN_ACK bị mất, máy nhận có thể đã lưu bản đúng trong khi máy gửi báo hết lượt thử.

Bên nhận xác minh đủ số byte đã khai báo và đúng SHA-256 trước khi lưu tệp. Benchmark còn so trực tiếp từng byte với bản gốc. Kênh có thể mất toàn bộ gói hoặc vượt ngân sách thử lại, khiến lượt truyền thất bại. Phiên truyền xử lý một tệp qua IPv4, dùng timeout cố định, không hỗ trợ tiếp tục phiên sau khi dừng tiến trình. CRC32 và SHA-256 ở đây kiểm tra hỏng dữ liệu ngẫu nhiên. Giao thức chưa có mã hoá, xác thực hoặc kiểm soát tắc nghẽn, nên bản đồ án phù hợp cho thử nghiệm trong mạng tin cậy.

## Kiểm thử và đo hiệu năng

```bash
python3 -m unittest -v
python3 benchmark.py --runs 3 --size-kib 128 --csv ket-qua-moi.csv
```

Kiểm thử xác định mô phỏng mất DATA, mất START và ACK điều khiển, lỗi CRC32, sai SHA-256, tệp rỗng, trùng tệp đích và hết lượt gửi lại. Benchmark chạy sender và receiver thành hai tiến trình UDP độc lập trên loopback. Nó kiểm tra lại SHA-256 và so trực tiếp từng byte của hai tệp. Tệp `ket-qua.csv` lưu số liệu từng lượt. Mỗi dòng là một lần thử thành công, với giá trị `sha256_match=True` nghĩa là cả hai phép kiểm đều khớp.

### Kết quả đo

Tệp 128 KiB, cửa sổ 8 gói, timeout 50 ms, tối đa 30 lần gửi lại mỗi gói. Mỗi dòng là trung bình của 3 lượt chạy với seed 11, 12 và 13 ở máy gửi. Máy nhận dùng seed tương ứng cộng 1.000. Giả lập áp dụng độc lập ở cả hai chiều.

| Mất gói mỗi chiều | Trễ mỗi chiều | Chế độ | Tệp khớp | Giây | MiB/s | DATA gửi lại |
| ---: | ---: | --- | ---: | ---: | ---: | ---: |
| 0% | 0 ms | Go-Back-N | 3/3 | 0,005 | 24,435 | 0 |
| 0% | 0 ms | Selective Repeat | 3/3 | 0,005 | 25,497 | 0 |
| 10% | 0–12 ms | Go-Back-N | 3/3 | 4,567 | 0,027 | 555,7 |
| 10% | 0–12 ms | Selective Repeat | 3/3 | 0,774 | 0,162 | 22,0 |
| 25% | 0–12 ms | Go-Back-N | 3/3 | 6,049 | 0,021 | 772,0 |
| 25% | 0–12 ms | Selective Repeat | 3/3 | 1,881 | 0,067 | 90,7 |

Selective Repeat giữ được các gói đến sớm trong cửa sổ và truyền lại ít gói DATA hơn khi kênh có mất gói và đảo thứ tự. Thời gian đo lấy từ lúc máy gửi khởi tạo phiên đến khi nhận FIN_ACK. Các số liệu là kết quả trên loopback với kênh giả lập, nên tốc độ qua mạng LAN thực tế có thể khác.

Trong lượt thử ban đầu dùng cửa sổ 16, timeout 75 ms và 18 lần gửi lại, Go-Back-N với seed 11 ở mức mất gói 25% và trễ 0–12 ms đã hết lượt gửi lại ở DATA 16. Bảng trên dùng cấu hình cửa sổ 8 cho cả hai chế độ. Các phép kiểm riêng đều qua, kể cả trường hợp vượt ngưỡng gửi lại không để lại tệp chưa hoàn chỉnh.
