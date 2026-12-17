"""Serial slave timing checks at ten sys_clk phase offsets (T = 10 ns).

- SPI and I2C with asymmetric clock high/low times at the boundaries
  documented in the README timing table.
- I2C with the master changing SDA only SETUP ns before SCL rises (legal
  per UM10204 whenever tSU;DAT < T).  Same-sample SDA/SCL changes must
  not be taken for START/STOP.
"""
import subprocess
import tempfile
from pathlib import Path


def sweep(bus, high, low, sim, **extra):
    top = bus + "_if_tb"
    clock = "SCK" if bus == "spi" else "SCL"
    params = {clock + "_HIGH": high, clock + "_LOW": low}
    if bus == "i2c":
        params["HOLD_CYC"] = 1
    params.update(extra)
    for phase in range(10):
        params["PHASE"] = phase
        args = ["iverilog", "-g2005", "-s", top, "-o", sim]
        for key, value in params.items():
            args.extend(["-P", f"{top}.{key}={value}"])
        subprocess.run(args + [f"../if/{bus}_slave.v", "regs_if.v", top + ".v"],
                       check=True)
        log = subprocess.check_output(["vvp", sim], universal_newlines=True)
        if "FAIL:" in log or f"PASS: {bus.upper()} integration" not in log:
            raise SystemExit(f"{bus} failed with {params}\n{log}")
    note = "".join(f" {k}={v}" for k, v in extra.items())
    print(f"PASS: {bus} high={high} ns low={low} ns{note}, 10 phases")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        for interface, minimum_low in (("spi", 30), ("i2c", 40)):
            for hi, lo in ((30, 80), (80, minimum_low), (30, minimum_low)):
                sweep(interface, hi, lo, str(Path(tmp) / "serial.sim"))
        for setup in (1, 4, 9):
            sweep("i2c", 100, 100, str(Path(tmp) / "serial.sim"), SETUP=setup)
