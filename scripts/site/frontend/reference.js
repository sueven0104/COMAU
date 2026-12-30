      // Equipment files are prepared by the browser on upload. Their object
      // URLs are owned by roadshow.release(), not by this download button.
      if (form.equipment) {
        const link = document.createElement('a');
        link.href = roadshow.path('/api/inquiry/' + batch + '/filled.xlsx');
        link.download = form.name;
        link.click();
        markSteps(3, 3);
        toast('已导出参考回填表，请人工核对');
        return;
      }
