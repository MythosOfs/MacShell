"""Golden test for MacShell/assets/about-info.sh: the facts "About This Linux" shows for faked firmware, CPU and GPU data."""
import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(os.environ.get("ABOUT_INFO_SCRIPT")
                      or pathlib.Path(__file__).resolve().parent.parent / "MacShell" / "assets" / "about-info.sh")
VGA = '01:00.0 "VGA compatible controller" "{}" "{}" -ra1 "Vendor" "Device 1"\n'


class AboutInfo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        for d in ("dmi", "cpu", "bin"):
            (self.tmp / d).mkdir()
        self.tool("systemd-detect-virt", "echo none")
        self.tool("lspci", "exit 0")
        self.osrel('NAME="Test Linux"\nID=test\n')

    def tool(self, name, body):
        path = self.tmp / "bin" / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def lspci(self, rows, class_filter=True):
        (self.tmp / "pci").write_text(rows, encoding="utf-8")
        self.tool("lspci", ("" if class_filter else 'case "$*" in *-d*) echo "lspci: Invalid class" >&2; exit 1 ;; esac\n')
                  + f'cat "{self.tmp}/pci"')

    def osrel(self, text):
        (self.tmp / "os-release").write_text(text, encoding="utf-8")

    def facts(self, **dmi):
        for name, value in dmi.items():
            (self.tmp / "dmi" / name).write_text(value + "\n", encoding="utf-8")
        src = SCRIPT.read_text(encoding="utf-8")
        for real, fake in (("/sys/class/dmi/id/", f"{self.tmp}/dmi/"), ("/sys/devices/system/cpu/", f"{self.tmp}/cpu/"),
                           ("/etc/os-release", f"{self.tmp}/os-release")):
            src = src.replace(real, fake)
        script = self.tmp / "about-info.sh"
        script.write_text(src, encoding="utf-8")
        r = subprocess.run(["sh", str(script)], env={"PATH": f"{self.tmp}/bin:/usr/bin:/bin", "HOME": str(self.tmp)},
                           capture_output=True, text=True, timeout=30, check=True)
        self.assertEqual(r.stderr, "")
        return dict(line.split("=", 1) for line in r.stdout.splitlines())

    def test_model_and_vendor_from_firmware(self):
        cases = [
            # Lenovo: the marketing name is in product_version
            (("LENOVO", "21HMCTO1WW", "ThinkPad X1 Carbon Gen 11", "LENOVO", "21HM", "10"),
             ("ThinkPad X1 Carbon Gen 11", "Laptop · LENOVO")),
            (("LENOVO", "21HMCTO1WW", "Not Specified", "LENOVO", "21HM", "10"), ("21HMCTO1WW", "Laptop · LENOVO")),
            # placeholders in any case: the board stands in, without the company suffix
            (("To Be Filled By O.E.M.", "System Product Name", "x", "ASUSTeK COMPUTER INC.", "ROG STRIX B550-F", "3"),
             ("ASUSTeK ROG STRIX B550-F", "Desktop · ASUSTeK")),
            (("Default string", "DEFAULT STRING", "", "None", "B550", "3"), ("B550", "Desktop")),
            (("Dell Inc.", "XPS\t13 9310", "", "Dell Inc.", "0MRT12", "31"), ("XPS13 9310", "Laptop · Dell")),
            (("", "", "", "", "", "30"), ("", "Tablet")),
        ]
        fields = ("sys_vendor", "product_name", "product_version", "board_vendor", "board_name", "chassis_type")
        for values, expected in cases:
            with self.subTest(values=values):
                got = self.facts(**dict(zip(fields, values)))
                self.assertEqual((got["model"], got["sub"]), expected)

    def test_missing_firmware_data_is_quiet(self):
        self.assertEqual(self.facts()["model"], "")

    def test_graphics_are_named_once_and_at_most_three(self):
        amd = VGA.format("Advanced Micro Devices, Inc. [AMD/ATI]", "Navi 48 [Radeon RX 9070]")
        self.lspci('00:01.0 "Audio device" "Intel Corporation" "HD Audio"\n' + amd + amd
                   + VGA.format("NVIDIA Corporation", "AD102 [GeForce RTX 4090]")
                   + VGA.format("Intel Corporation", "UHD Graphics 770") + VGA.format("Matrox Corporation", "G200"))
        self.assertEqual(self.facts()["gpu"], "AMD Radeon RX 9070|NVIDIA GeForce RTX 4090|Intel UHD Graphics 770")

    def test_graphics_with_an_lspci_that_rejects_the_class_filter(self):
        self.lspci(VGA.format("NVIDIA Corporation", "AD102 [GeForce RTX 4090]"), class_filter=False)
        self.assertEqual(self.facts()["gpu"], "NVIDIA GeForce RTX 4090")

    def test_cores_count_each_sibling_group_once(self):
        # two hyper-threaded cores and two single-thread cores (a hybrid CPU)
        for cpu, siblings in enumerate(("0-1", "0-1", "2-3", "2-3", "4", "5")):
            topo = self.tmp / "cpu" / f"cpu{cpu}" / "topology"
            topo.mkdir(parents=True)
            (topo / "core_cpus_list").write_text(siblings + "\n", encoding="utf-8")
        self.tool("nproc", "echo 6")
        self.assertEqual(self.facts()["cpusub"], "4 cores, 6 threads")

    def test_cores_fall_back_to_lscpu(self):
        self.tool("lscpu", "printf '# CORE,SOCKET\\n0,0\\n0,0\\n1,0\\n1,0\\n'")
        self.tool("nproc", "echo 4")
        self.assertEqual(self.facts()["cpusub"], "2 cores, 4 threads")

    def test_system_name_drops_the_linux_suffix(self):
        for name, expected in (("Debian GNU/Linux", "Debian"), ("Arch Linux", "Arch"), ("Fedora", "Fedora")):
            with self.subTest(name=name):
                self.osrel(f'NAME="{name}"\nVERSION_ID=1\n')
                self.assertEqual(self.facts()["osname"], expected)


if __name__ == "__main__":
    unittest.main()
