"""Check asymmetric serial clock pulses at ten phase offsets (T = 10 ns)."""
import subprocess
import tempfile
from pathlib import Path


def sweep(bus, high, low, sim):
    top = bus + "_if_tb"
    clock = "SCK" if bus == "spi" else "SCL"
    params = {clock + "_HIGH": high, clock + "_LOW": low}
    if bus == "i2c":
        params["HOLD_CYC"] = 1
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
    print(f"PASS: {bus} high={high} ns low={low} ns, 10 phases")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        for interface, minimum_low in (("spi", 30), ("i2c", 40)):
            for hi, lo in ((30, 80), (80, minimum_low), (30, minimum_low)):
                sweep(interface, hi, lo, str(Path(tmp) / "serial.sim"))
