import queue
import warnings
from pathlib import Path

import customtkinter as ctk
import toml
from dirigo import io
from dirigo.components.hardware import NotConfiguredError
from dirigo.main import Dirigo
from dirigo.plugins.processors import RollingAverageProcessor
from dirigo.sw_interfaces import Acquisition, Display, Processor
from platformdirs import user_config_dir

from dirigo_gui.components.acquisition_control import (
    AcquisitionControl,
    FrameSpecificationControl,
    StackSpecificationControl,
    TimingIndicator,
)
from dirigo_gui.components.detector_control import DetectorSetControl
from dirigo_gui.components.display_control import DisplayControl
from dirigo_gui.components.laser_control import LaserControl
from dirigo_gui.components.stage_control import StageControl
from dirigo_gui.components.writer_control import WriterControl
from dirigo_gui.widgets.image_display import LiveViewer


class LeftPanel(ctk.CTkFrame):
    def __init__(self, parent, diri: Dirigo, start_callback, stop_callback):
        super().__init__(parent, width=200, corner_radius=0)
        self._start_callback = start_callback
        self._stop_callback = stop_callback

        try:
            digitizer = diri.hw.digitizer
            digitizer.load_profile("default_profile")
            sample_rate = digitizer.sample_clock.rate

        except NotConfiguredError:
            raise RuntimeError("Digitizer not configured")

        try:
            _ = diri.hw.preferred_z_motor
            show_stack_button = True
        except NotConfiguredError:
            show_stack_button = False
        self.acquisition_control = AcquisitionControl(
            parent=self, 
            start_callback=self._start_callback, 
            stop_callback=self._stop_callback,
            show_stack_button=show_stack_button,
        )
        
        self.timing_indicator = TimingIndicator(self, diri.hw)
        self.frame_specification = FrameSpecificationControl(self, self.timing_indicator, sample_rate)
        
        self.timing_indicator.update_indicator(self.frame_specification.generate_spec())

        self.acquisition_control.pack(pady=10, padx=10, fill="x")
        self.frame_specification.pack(pady=10, padx=10, fill="x")
        try: # Try to use a z-axis motor
            z_scanner = diri.hw.preferred_z_motor # try access
            self.stack_specification = StackSpecificationControl(self, self.frame_specification)
            self.stack_specification.pack(pady=10, padx=10, fill="x")
        except NotConfiguredError:
            z_scanner = None # no stack acquisitions without a z objective scanner
        self.timing_indicator.pack(pady=10, padx=10, fill="x")

        # ! Note that this does not allow for Z-axis PRESENT, XY ABSENT
        try: 
            self.stage_control = StageControl(
                self, 
                diri.hw.stages, 
                z_scanner,
            )
            self.stage_control.pack(side=ctk.BOTTOM, fill="x", padx=10, pady=5)
        except NotConfiguredError:
            pass # no stage


class RightPanel(ctk.CTkFrame):
    def __init__(self, parent, controller: Dirigo, toggle_theme_callback):
        super().__init__(parent, width=200, corner_radius=0)

        self._toggle_theme_callback = toggle_theme_callback

        try:
            detectors = controller.hw.detectors
            self.detector_control = DetectorSetControl(self, detectors)
            self.detector_control.pack(padx=10, pady=10, fill="x")
        except NotConfiguredError:
            pass

        try:
            beam_attenuator = controller.hw.beam_attenuator
            self.laser_control = LaserControl(self, beam_attenuator)
            self.laser_control.pack(padx=10, pady=10, fill="x")
        except NotConfiguredError:
            pass           
        
        self.display_control = DisplayControl(self, controller)
        self.display_control.pack(padx=10, pady=10, fill="x")

        self.writer_control = WriterControl(self)
        self.writer_control.pack(padx=10, pady=10, fill="x")

        self.theme_switch = ctk.CTkSwitch(self, text="Color Mode: ", command=self._toggle_theme_callback)
        self.theme_switch.pack(side=ctk.BOTTOM, pady=10, padx=10, fill="x")


class ReferenceGUI(ctk.CTk):
    def __init__(self, dirigo_controller: Dirigo):
        super().__init__()

        self.dirigo = dirigo_controller

        self.acquisition: Acquisition | None = None
        self.processor: Processor | None = None
        self.display: Display | None = None
        self.inbox = queue.Queue() # to receive queued data from Display

        self.title("Dirigo Reference GUI")
        self._configure_ui()
        self._restore_settings()

        self.protocol("WM_DELETE_WINDOW", self.on_close_request) # custom close function

    def _configure_ui(self):
        self.left_panel = LeftPanel(
            parent=self,
            diri=self.dirigo,
            start_callback=self.start_acquisition,
            stop_callback=self.stop_acquisition,
        )
        self.acquisition_control = self.left_panel.acquisition_control # pass refs up to the parent GUI for easier access
        self.frame_specification = self.left_panel.frame_specification
        try:
            self.stack_specification = self.left_panel.stack_specification
        except AttributeError:
            pass
        try:
            self.stage_control = self.left_panel.stage_control
        except AttributeError:
            pass
        self.left_panel.pack(side=ctk.LEFT, fill=ctk.Y)

        self.right_panel = RightPanel(
            parent=self, 
            controller=self.dirigo,
            toggle_theme_callback=self.toggle_mode
        )
        self.display_control = self.right_panel.display_control 
        self.writer_control = self.right_panel.writer_control
        self.right_panel.pack(side=ctk.RIGHT, fill=ctk.Y)

        self.viewer = LiveViewer(
            parent  = self,
            width   = int(self.frame_specification.shape_width.get()), 
            height  = int(self.frame_specification.shape_height.get()),
        )
        self.viewer.pack(expand=True, padx=10, pady=10)

        self.bind("<Control-equal>", lambda e: self.viewer.cycle_zoom(+1))
        self.bind("<Control-minus>", lambda e: self.viewer.cycle_zoom(-1))

    def _restore_settings(self):
        config_dir = Path(user_config_dir("Dirigo-GUI", "Dirigo"))

        try:
            with open(config_dir / "settings.toml", "r") as file:
                settings = toml.load(file)
            # Populate GUI

            if settings["window_color_mode"] == "Dark":
                self.right_panel.theme_switch.select()
            else:
                self.right_panel.theme_switch.deselect()
            ctk.set_appearance_mode(settings["window_color_mode"])

            i = 0
            while f"channel_{i}" in settings:
                channel_settings = settings[f"channel_{i}"]
                channel_frame = self.display_control.channel_frames[i]
                channel_frame.enabled = channel_settings["enabled"]
                channel_frame.color_vector_name = channel_settings["color_vector"]
                channel_frame.min = channel_settings["display_min"]
                channel_frame.max = channel_settings["display_max"]
                i += 1

            self.display_control.gamma.delete(0, ctk.END)
            self.display_control.gamma.insert(0, str(float(settings["gamma"])))

        except FileNotFoundError:
            warnings.warn("Could not find GUI settings file. Using defaults.", UserWarning)

    def start_acquisition(self, log_frames: bool = False, acq_name: str = 'raster_frame'):
        if acq_name not in {'raster_frame', 'raster_stack'}:
            raise ValueError("Unsupported Acquistion type: {acq_type}") 
        self.display_count = 0
        self.tk_image = None # resets the previous image if it exists

        # Over-ride default spec with settings from the GUI
        if acq_name == 'raster_frame':
            spec = self.frame_specification.generate_spec()
        elif acq_name == 'raster_stack':
            spec = self.stack_specification.generate_spec()
        if not log_frames:
            # in focus mode, don't save frames and run indefinitely
            spec.buffers_per_acquisition = -1 # -1 codes for infinite

        # Create workers
        self.acquisition = self.dirigo.make_acquisition(acq_name, spec=spec)
        self.processor   = self.dirigo.make_processor("raster_frame", upstream=self.acquisition)
        self.averager    = self.dirigo.make_processor("rolling_average", upstream=self.processor)
        self.display     = self.dirigo.make_display_processor("frame", upstream=self.averager)
        assert isinstance(self.averager, RollingAverageProcessor)

        # Connect Display(Worker) to GUI LiveViewer
        self.display.add_subscriber(self.viewer) # type: ignore
        self.viewer.configure_size(spec.pixels_per_line, spec.lines_per_frame)

        # Link workers to GUI control elements
        self.display_control.link_averager_worker(self.averager)
        self.display_control.link_display_worker(self.display)

        if log_frames:        
            if self.writer_control.save_raw_checkbox.get():
                # To save 'raw', directly connect the Acquisition to Writer
                self.writer = self.dirigo.make("writer", "tiff", upstream=self.acquisition)
                self.writer.basename = self.writer.basename + "_raw"
                self.writer.frames_per_file = self.writer.frames_per_file
            else:
                # Save processed (e.g. resampled/dewarped) frames by connecting to Processor
                if hasattr(self.acquisition.spec, '_saved_frames_per_step'):
                    self.averager.n_frame_average = self.acquisition.spec._saved_frames_per_step
                    self.averager._skip_n_frames = self.acquisition.spec._saved_frames_per_step - 1
                self.writer = self.dirigo.make_writer("tiff", upstream=self.averager)

            if acq_name == 'raster_stack':
                self.writer.mode = 'z-stack'

            self.writer_control.link_writer_worker(self.writer)
        else:
            self.writer = None

        self.dirigo.start()

        # Start polling for acquisition ended, trigger controls update if ended
        self.poll_acquisition_status()

    def poll_acquisition_status(self, interval_ms: int = 100):
        if self.acquisition is None:
            raise RuntimeError("Acquisition not initialized")
        if not self.acquisition.is_alive():
            self.stop_acquisition() 
            # terminates the polling loop
        else:
            self.after(interval_ms, self.poll_acquisition_status, interval_ms)

    def stop_acquisition(self):
        self.dirigo.stop()
        self.acquisition_control.stopped()

    def toggle_mode(self):
        current_mode = ctk.get_appearance_mode()
        new_mode = "Light" if current_mode == "Dark" else "Dark"
        ctk.set_appearance_mode(new_mode)

    def on_close_request(self):
        """
        Called when the user clicks the window 'X' button.
        """
        if self.acquisition_control.acquisition_running:
            # Signal the acquisition to stop
            self.stop_acquisition()

            # Start polling or waiting to check if the acquisition is truly stopped
            self.after(100, self._check_acquisition_stopped)
        else:
            # No acquisition running, so we can close immediately
            self.destroy()

    def _check_acquisition_stopped(self):
        """
        Poll the acquisition-running status or check if threads have exited.
        If the acquisition is done, destroy the GUI.
        Otherwise, keep polling until it is complete.
        """
        if not self.acquisition_control.acquisition_running:
            # The acquisition is fully stopped now; destroy the main window
            self.destroy()
        else:
            # Still waiting for acquisition to finish, check again in 100ms
            self.after(100, self._check_acquisition_stopped)

    def destroy(self):
        # Save GUI settings
        self._save_gui_settings()

        # Close Tkinter
        return super().destroy()
    
    def _save_gui_settings(self):
        # save GUI properties
        config_dir = Path(user_config_dir("Dirigo-GUI", "Dirigo"))
        config_dir.mkdir(parents=True, exist_ok=True)
        
        settings = {}

        # Light/Dark mode
        mode = "Dark" if self.right_panel.theme_switch.get() else "Light"
        settings["window_color_mode"] = mode

        for channel_frame in self.display_control.channel_frames:
            channel_settings = {}
            channel_settings["enabled"] = channel_frame.enabled
            channel_settings["color_vector"] = channel_frame.color_vector_var.get() # Cyan, Gray, etc
            channel_settings["display_min"] = channel_frame.min
            channel_settings["display_max"] = channel_frame.max
            
            settings[f"channel_{channel_frame.index}"] = channel_settings

        settings["gamma"] = self.display_control.gamma.get()

        with open(config_dir / "settings.toml", "w") as file:
            toml.dump(settings, file)

        # Save last configured spec
        spec_path = io.config_path() / "acquisition" / "frame" / "gui_spec.toml"
        spec_path.parent.mkdir(parents=True, exist_ok=True)
        with open(spec_path, mode="w", encoding="utf-8") as file:
            spec = self.frame_specification.generate_spec()
            spec_dict = {}
            spec_dict["bidirectional_scanning"] = spec.bidirectional_scanning
            spec_dict["line_width"] = spec.line_width
            spec_dict["frame_height"] = spec.frame_height
            spec_dict["pixel_size"] = spec.pixel_size
            spec_dict["pixel_height"] = spec.pixel_height
            spec_dict["line_duty_cycle"] = spec.line_duty_cycle
            spec_dict["frames_per_acquisition"] = spec.frames_per_acquisition
            spec_dict["digitizer_profile"] = spec.digitizer_profile
            if spec.pixel_time:
                spec_dict["pixel_time"] = spec.pixel_time
            toml.dump(spec_dict, file)


def main():
    dirigo = Dirigo()
    gui = ReferenceGUI(dirigo)
    gui.mainloop()


if __name__ == "__main__":
    main()
