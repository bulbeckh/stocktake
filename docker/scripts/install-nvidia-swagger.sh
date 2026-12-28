#!/usr/bin/env bash
set -euo pipefail

# Create the shared Python environment used to build and run ROS Python
# packages.  System site packages keep ROS Python modules and apt-installed
# dependencies (for example OpenCV) available inside the environment.
VENV_DIR="${VIRTUAL_ENV:-/.venv}"
python3 -m venv --system-site-packages "${VENV_DIR}"

# Activate it
source "${VENV_DIR}/bin/activate"

# Prevent colcon from traversing the venv
touch "${VENV_DIR}/COLCON_IGNORE"

# Install system dependencies non-interactively
sudo DEBIAN_FRONTEND=noninteractive apt-get update
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
    libglib2.0-0 \
    #libgl1-mesa-glx \
    #git \
    #git-lfs \

# Initialize git-lfs
#git lfs install --skip-repo

# Clone SWAGGER into current directory
#if [ ! -d "${ROOT_DIR}/SWAGGER" ]; then
    #git clone https://github.com/nvidia-isaac/SWAGGER.git \
        #"${ROOT_DIR}/SWAGGER"
#fi

git clone https://github.com/nvidia-isaac/SWAGGER.git /SWAGGER

cd "/SWAGGER"

# This is the last SWAGGER mainline revision before its NumPy 2 migration.
# It declares numpy >=1.21.0,<2.0, which is compatible with Ubuntu's OpenCV.
git checkout 2fd1e7f617f80f52374f85b11535fd715eb0bc4e

# Pull large files
#git lfs pull

# Upgrade pip tooling and install Colcon in the environment used for workspace
# builds. The Ubuntu OpenCV package is built against the NumPy 1 ABI, so keep
# the SWAGGER environment below NumPy 2.
python -m pip install --upgrade pip setuptools wheel pyyaml "numpy<2"
# `--system-site-packages` makes the Ubuntu Colcon distribution visible, but
# Colcon must be installed in this venv to create /.venv/bin/colcon.
python -m pip install --upgrade --ignore-installed colcon-common-extensions

# Install SWAGGER into the virtual environment
python -m pip install "numpy<2" .

rm -rf /SWAGGER

